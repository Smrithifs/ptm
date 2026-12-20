"""Merchant screen: one question at a time, with the proof building beside it.

Voice is record-and-transcribe, not a live conversation: the transcript is
always shown for the merchant to check before it becomes an answer.
"""
from __future__ import annotations

import json

import streamlit as st

from ai.credit_memo import build_memo
from ai.interview import SLOT_BY_ID, SLOTS, InterviewEngine, transcribe
from ai.store import CaseStore
from ai import llm, sarvam, tts
from ui import components as c
from ui import demo_case as dc
from ui.theme import html, indian, text
from ui.i18n import t

LANGS = {"en": "English", "hi": "हिन्दी", "kn": "ಕನ್ನಡ", "ta": "தமிழ்"}
SPEECH = {"en": "en-IN", "hi": "hi-IN", "kn": "kn-IN", "ta": "ta-IN"}
YES_NO = {"en": ("Yes, correct", "No"), "hi": ("हाँ, सही है", "नहीं"), "kn": ("ಹೌದು, ಸರಿ", "ಇಲ್ಲ"), "ta": ("ஆம், சரி", "இல்லை")}


def _case(store: CaseStore, merchant: dict, lang: str) -> str:
    key = f"case_{merchant['id']}"
    if key not in st.session_state:
        found = next((x for x in store.list_cases() if x["merchant_id"] == merchant["id"]
                      and x["status"] == "open"), None)
        st.session_state[key] = (found["case_id"] if found
                                 else dc.new_case(store, merchant, lang)[0])
    return st.session_state[key]


def _engine(store: CaseStore, merchant: dict, case_id: str, lang: str) -> InterviewEngine:
    key = f"engine_{case_id}"
    eng = st.session_state.get(key)
    if eng is None:
        eng = InterviewEngine(store.load_ledger(case_id, merchant["id"]), lang,
                              turns=store.turns(case_id))
        st.session_state[key] = eng
    if eng.lang != lang:                # re-ask the open question in the new language
        eng.lang = lang
        eng._current = eng._pending_confirm = None
    return eng


@st.cache_data(show_spinner=False, max_entries=200)
def _spoken(question: str, lang: str) -> bytes:
    """Pressing Listen is the request; no merchant recording is sent."""
    return tts.speak(question, llm.ProcessingContext(True, True), lang)


def _listen(question: str, lang: str) -> None:
    """Reads the question aloud with the browser's own voice (nothing is sent)."""
    payload = json.dumps({"t": question, "l": SPEECH[lang]}).replace("<", "\\u003c")
    st.iframe(f"""<style>body{{margin:0;font-family:system-ui}}button{{font:600 15px system-ui;
      color:#8E1B2E;background:#1A1A1A;border:1px solid #8E1B2E;border-radius:8px;padding:9px 15px;cursor:pointer;color:#fff}}
      button:hover{{border-color:#8E1B2E;background:#8E1B2E}}button:focus-visible{{outline:2px solid #8E1B2E;outline-offset:-3px}}
      span{{font-size:14px;color:#B0B0B0;margin-left:10px}}</style>
      <button id=b>Listen to the question</button><span id=s role=status></span><script>
      const q={payload},s=window.speechSynthesis,m=document.getElementById('s');
      if(s){{s.getVoices();}}
      document.getElementById('b').onclick=()=>{{
        if(!s){{m.textContent='Not supported in this browser';return}}
        const voices=s.getVoices();
        const langPrefix=q.l.slice(0,2);
        let v=voices.find(v=>v.lang.replace('_','-').startsWith(langPrefix));
        if(!v){{m.textContent='No voice for this language on this device';return}}
        m.textContent='';s.cancel();const u=new SpeechSynthesisUtterance(q.t);u.voice=v;u.lang=v.lang;u.rate=.92;s.speak(u)}}
      </script>""", height=44)


def _respond(store, case_id, eng, merchant, answer, via="") -> None:
    res = dc.submit(store, case_id, eng, merchant, answer, via)
    if res["status"] in ("extract_failed", "handoff"):
        st.session_state["flash"] = (
            "That answer wasn't clear. " + res.get("note", "").capitalize() + "."
            if res["status"] == "extract_failed" else
            "Skipped for now. A person will follow up on that question.")
    st.rerun()


def _question(store, case_id, eng, merchant, lang, live_ai: bool) -> None:
    q = eng.next_question()
    answered = sum(1 for v in eng.answered.values() if v != "declined")
    if q is None:
        st.progress(1.0, text=f"Interview finished, {answered} answers recorded")
        html('<p class="bc-q">Thank you. That is everything we need to ask.</p>')
        st.write("Add an invoice or khata page to back up your answers.")
        return
    done = len(set(eng.answered) | eng.declined)
    st.progress(min(1.0, done / len(SLOTS)), text=f"{done} of {len(SLOTS)} topics covered")
    if flash := st.session_state.pop("flash", None):
        st.warning(flash)
    if q.reason in ("followup", "clarify"):
        html('<div class="bc-why">Asked because your answer and the records differ.</div>')
    html(f'<p class="bc-q" lang="{lang}">{text(q.text)}</p>')
    uid = f"{case_id}_{len(eng.history)}_{q.reason}_{lang}"
    # Kannada and Tamil voices are missing on most laptops, so those are
    # read by Sarvam or Gemini; English and Hindi use the device's own voice. Only the question is sent.
    if lang in ("kn", "ta") and (
            sarvam.enabled() or (not dc.offline() and llm.provider_name() == "gemini")):
        if st.button("Listen to the question" if lang == "en" else t("listen_question", lang),
                     icon=":material/volume_up:", key=f"say_{uid}"):
            try:
                with st.spinner("…"):
                    st.audio(_spoken(indian(q.text), lang), format="audio/wav", autoplay=True)
            except Exception as exc:
                st.error(str(exc))
    else:
        _listen(indian(q.text), lang)

    if q.reason == "confirm":
        yes, no = YES_NO[lang]
        a, b, _ = st.columns([2, 1, 1])
        if a.button(yes, type="primary", key=f"y_{uid}", width="stretch"):
            _respond(store, case_id, eng, merchant, "yes")
        if b.button(no, key=f"n_{uid}", width="stretch"):
            _respond(store, case_id, eng, merchant, "no")
        return

    if live_ai:
        audio = st.audio_input(t("speak_answer", lang), key=f"au_{uid}",
                               sample_rate=None)    # Safari rejects a forced 16 kHz
        tx_key = f"tx_{uid}"
        if audio is not None and tx_key not in st.session_state:
            with st.spinner(t("writing_down", lang)):
                try:
                    st.session_state[tx_key] = transcribe(audio.getvalue(), lang,
                                                          ctx=dc.ai_context(case_id))
                except Exception as exc:
                    st.error(f"{t('could_not_transcribe', lang)}: {exc} {t('type_answer', lang)}")
        if heard := st.session_state.get(tx_key):
            html(f'<div class="bc-issue"><h4>{t("we_heard", lang)}</h4><p>{text(heard)}</p></div>')
            if st.button(t("use_answer", lang), type="primary", key=f"use_{uid}"):
                _respond(store, case_id, eng, merchant, heard, "voice transcript")
    with st.form(f"f_{uid}", border=False):
        typed = st.text_input(t("or_type", lang) if live_ai else t("your_answer", lang),
                              placeholder="For example 2 lakh" if
                              SLOT_BY_ID[q.slot_id].kind == "money" else "")
        a, b, _ = st.columns([2, 2, 1])
        sent = a.form_submit_button(t("save_answer", lang), type="secondary" if live_ai else "primary",
                                    width="stretch")
        skip = b.form_submit_button(t("dont_know", lang), width="stretch")
    if skip:
        _respond(store, case_id, eng, merchant, "don't know")
    if sent:
        if typed.strip():
            _respond(store, case_id, eng, merchant, typed)
        st.warning("Type an answer, or choose “I don't know”.")


def _answers(eng: InterviewEngine, lang: str) -> None:
    rows = []
    for slot in SLOTS:
        fact = next((eng.ledger.latest(f) for f in slot.ledger_fields
                     if eng.ledger.latest(f)), None)
        if fact is not None:
            rows.append((c.label(fact.field), c.money(fact.field, fact.value)))
        elif slot.slot_id in eng.declined:
            rows.append((c.label(slot.ledger_fields[0]), "Not known"))
    if rows:
        with st.expander(f'{t("answers_so_far", lang)} ({len(rows)})'):
            html('<div class="bc-log">' + "".join(
                f'<div class="bc-said"><span>{text(a)}</span><b>{text(b)}</b></div>'
                for a, b in rows) + "</div>")


def _read(store, case_id, merchant, data, mime, sample: bool, live_ai: bool) -> None:
    recorded = sample and not live_ai
    if recorded:
        st.session_state["doc_note"] = "Showing the recorded reading of this sample."
    with st.spinner("Reading the document…"):
        try:
            out = dc.read(store, case_id, merchant, data, mime, recorded=recorded)
        except Exception as exc:
            if not sample:
                st.error(f"Could not read this photo: {exc}")
                return
            out = dc.read(store, case_id, merchant, data, mime, recorded=True)
            st.session_state["doc_note"] = "Live reading was unavailable. This is the recorded sample reading."
    st.session_state[f"doc_{case_id}"] = (out, data)
    st.rerun()


def _documents(store, case_id, eng, merchant, lang: str, live_ai: bool) -> None:
    st.subheader(t("bills_and_khata", lang))
    have = {d["document_id"] for d in store.documents(case_id)}
    pending = st.session_state.get(f"doc_{case_id}")
    if pending:
        out, data = pending
        kind = {"khata": "Khata page", "supplier_invoice": "Supplier invoice"}.get(
            out["document_type"], "Unrecognised document")
        if note := st.session_state.get("doc_note"):
            st.info(note)
        a, b = st.columns([2, 3])
        a.image(data, width="stretch")
        with b:
            st.markdown(f"**{kind}**")
            html('<div class="bc-log">' + "".join(
                f'<div class="bc-said"><span>{text(c.label(f.field))}</span>'
                f'<b>{text(c.money(f.field, f.value))}</b></div>' for f in out["facts"]) + "</div>")
            c.stock_table(out.get("result", {}))
            for issue in out.get("issues", []):
                st.warning(indian(str(issue)))
            duplicate = out["status"] == "duplicate" or out.get("document_id") in have
            if duplicate:
                st.warning("This document is already in the evidence, so it won't be counted twice.")
            if out["facts"] and not duplicate and st.button(
                    "These are right, add them", type="primary", key=f"ok_{case_id}", width="stretch"):
                dc.accept_document(store, case_id, eng.ledger, merchant, out)
                eng.report = None
                st.session_state.pop(f"doc_{case_id}")
                st.session_state.pop("doc_note", None)
                st.rerun()
            if st.button("Discard", key=f"no_{case_id}", width="stretch"):
                st.session_state.pop(f"doc_{case_id}")
                st.session_state.pop("doc_note", None)
                st.rerun()
        return
    for d in store.documents(case_id):
        st.markdown(f":material/check: {t('khata_page', lang) if d['document_type'] == 'khata' else t('supplier_invoice', lang)} added")
        c.stock_table(d["extraction"].get("result", {}))
    if merchant.get("demo"):
        samples = dc.sample_docs(merchant)
        cols = st.columns(len(samples))
        for col, (name, path) in zip(cols, samples.items()):
            if col.button(f"Sample {name.lower()}", key=f"s_{name}_{case_id}",
                          icon=":material/receipt_long:", width="stretch"):
                _read(store, case_id, merchant, path.read_bytes(), "image/png", sample=True,
                      live_ai=live_ai)
    if live_ai:
        up = st.file_uploader(t("add_photo", lang), type=["jpg", "jpeg", "png"], key=f"up_{case_id}")
        if up is not None and st.button(t("read_photo", lang), type="primary", key=f"rd_{case_id}"):
            _read(store, case_id, merchant, up.getvalue(), up.type, sample=False,
                  live_ai=live_ai)


def render(merchant: dict) -> None:
    store = CaseStore(dc.DB_PATH)
    default = merchant.get("language", "en")
    shown = st.session_state.get(f"lang_{merchant['id']}") or default
    a, b = st.columns([3, 2], vertical_alignment="bottom")
    with a:
        st.header(merchant["name"])
        st.caption(f"{merchant['shop_type']}, {merchant['city']}. {t('synthetic_merchant', shown)}")
    lang = b.segmented_control(t("interview_language", shown), list(LANGS), format_func=LANGS.get,
                               default=default, required=True, key=f"lang_{merchant['id']}")
    case_id = _case(store, merchant, lang)
    eng = _engine(store, merchant, case_id, lang)

    left, right = st.columns([6, 5], gap="medium")
    with left, st.container(key="talk"):
        live_ai = False
        if dc.offline():
            st.caption(t("offline_demo", lang))
        else:
            live_ai = st.toggle(f"**{t('answer_by_voice', lang)}**", key=f"consent_{case_id}")
            st.caption(t("voice_caption", lang))
            if not live_ai:
                st.info("Turn this on to record your answer.",
                        icon=":material/mic:")
        _question(store, case_id, eng, merchant, lang, live_ai)
        _answers(eng, lang)
    with right:
        with st.container(key="proof"):
            memo = build_memo(eng.ledger, merchant, documents=dc.documents(store, case_id),
                              version="live")
            c.proof_bar(memo, merchant["name"])
        with st.container(key="docs"):
            _documents(store, case_id, eng, merchant, lang, live_ai)
        if eng.next_question() is None:
            c.closing_review(memo)
        with st.container(horizontal=True):
            if merchant.get("demo") and not eng.done_reason and st.button(
                    "Fill sample answers", icon=":material/fast_forward:", key=f"fill_{case_id}"):
                dc.fill_sample_answers(store, case_id, eng, merchant)
                st.rerun()
            if st.button(t("start_new_case", lang), icon=":material/restart_alt:", key=f"new_{case_id}"):
                store.set_case_status(case_id, "closed")
                st.session_state.pop(f"case_{merchant['id']}")
                st.session_state.pop(f"doc_{case_id}", None)
                st.rerun()
    store.close()
