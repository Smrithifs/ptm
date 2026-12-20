"""Fetch the interview questions' audio once, so Listen is instant on stage."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv               # noqa: E402
from ai import llm, tts                      # noqa: E402
from ai.interview import SLOTS               # noqa: E402
from ui.theme import indian                  # noqa: E402

load_dotenv()
ctx = llm.ProcessingContext(True, True)
for lang in ("kn", "ta"):   # Hindi and English use the device voice
    ok = 0
    for slot in SLOTS:
        for _ in range(2):
            try:
                tts.speak(indian(slot.questions[lang]), ctx, lang)
                ok += 1
                break
            except llm.LLMError as exc:
                error = exc
        else:
            print(f"  {lang} {slot.slot_id}: {error}", flush=True)
    print(f"{lang}: {ok}/{len(SLOTS)} ready", flush=True)
