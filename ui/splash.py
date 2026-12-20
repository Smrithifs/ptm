"""Opening screen: the Udaan artwork, a cat whose eyes move, and our story."""
from __future__ import annotations

import base64
from functools import lru_cache
from pathlib import Path

import streamlit as st

ASSETS = Path(__file__).resolve().parent.parent / "assets"


@lru_cache(maxsize=None)
def _uri(name: str) -> str:
    kind = {"jpg": "jpeg"}.get(name.rsplit(".", 1)[1], name.rsplit(".", 1)[1])
    return f"data:image/{kind};base64," + base64.b64encode((ASSETS / name).read_bytes()).decode()


STORY = (
    "Every morning, the shutter goes up before the bank opens.",
    "Ravi says he sells two lakh rupees a month.",
    "A lender sees only what left a trail.",
    "The cash in the drawer. The khata. The supplier's trust.",
    "None of it counts.",
    "We think a hustle should count.",
    "So speak, in your own language.",
    "Show your khata. Show your bills.",
    "We mark what is proven, and what is only said.",
    "No black box. A person decides.",
    "Your Hustle. Your Credit. Your Udaan.",
)


def _markup() -> str:
    lines = "".join("<p>" + " ".join(f"<span>{w}</span>" for w in line.split()) + "</p>"
                    for line in STORY)
    return f"""<style>
@import url('https://fonts.googleapis.com/css2?family=Anek+Latin:wght@500;600;700&display=swap');
html, body {{ margin: 0; background: #07060a; scrollbar-width: none; }}
.ud-hero, .ud-story {{ font-family: 'Anek Latin',system-ui,sans-serif; }}
.ud-hero {{ position: relative; height: 100vh; overflow: hidden;
  background: url({_uri("udaan_velvet.jpg")}) center / cover; }}
.ud-hero img {{ position: absolute; }}
.ud-rug {{ right: 0; top: 0; height: 100%; }}
.ud-lilies {{ left: 0; bottom: 0; height: min(42vh, 46vw); }}
.ud-cat {{ position: absolute; top: 27.3vh; right: 7.1vh; width: 25.7vh; }}
.ud-cat img {{ position: static; display: block; width: 100%; }}
.ud-eye {{ position: absolute; aspect-ratio: 1; border-radius: 50%; background: #C9CB3E; overflow: hidden;
  animation: ud-blink 6s infinite; }}
.ud-eye i {{ position: absolute; inset: 23%; border-radius: 50%; background: #0d0505;
  animation: ud-look 6s ease-in-out infinite; }}
@keyframes ud-look {{ 0%,12%,100% {{ transform: translate(0,0); }} 22%,38% {{ transform: translate(-42%,-14%); }}
  52%,68% {{ transform: translate(40%,14%); }} 80%,88% {{ transform: translate(0,40%); }} }}
@keyframes ud-blink {{ 0%,92%,100% {{ transform: scaleY(1); }} 95% {{ transform: scaleY(.08); }} }}
.ud-words {{ position: absolute; left: 0; right: 0; top: 34vh; text-align: center; padding: 0 16px;
  text-shadow: 0 3px 18px rgba(30,0,8,.85); }}
.ud-words h1 {{ font-size: clamp(4.5rem, 15vh, 9rem); line-height: 1.05; margin: 0; padding: 0;
  color: #F7E9CF; font-weight: 700; font-family: inherit; }}
.ud-words p {{ font-size: clamp(1.2rem, 3.4vh, 2rem); margin: 10px 0 0; color: #F1D9B0; font-weight: 500; }}
.ud-hint {{ position: absolute; bottom: 15vh; width: 100%; text-align: center; color: #F1D9B0; margin: 0; }}
.ud-story {{ padding: 22vh 8vw 40vh; background:
  radial-gradient(70% 18% at 0% 0%, rgba(255,112,26,.55), transparent 70%),
  radial-gradient(70% 20% at 100% 55%, rgba(255,60,30,.38), transparent 70%),
  radial-gradient(90% 22% at 20% 100%, rgba(255,140,40,.55), transparent 70%),
  url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='180' height='180'%3E%3Cfilter id='n'%3E%3CfeTurbulence baseFrequency='.85' numOctaves='2' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='180' height='180' filter='url(%23n)' opacity='.22'/%3E%3C/svg%3E"),
  #07060a; }}
.ud-story p {{ font-size: clamp(1.9rem, 4.6vw, 3.8rem); line-height: 1.2; font-weight: 600;
  max-width: 21ch; margin: 0 auto 9vh; color: #FFF6E6; text-wrap: balance; }}
.ud-story p:last-child {{ color: #FFB347; }}
.ud-story span {{ opacity: .13; transition: opacity .35s ease; }}
.ud-story span.on {{ opacity: 1; }}
@media (max-width: 720px) {{ .ud-rug {{ right: -12vh; }} .ud-cat {{ right: 2vw; top: 18vh; width: 20vh; }} }}
@media (prefers-reduced-motion: reduce) {{ .ud-eye, .ud-eye i {{ animation: none; }} .ud-story span {{ opacity: 1; }} }}
</style>
<div class="ud-hero">
  <img class="ud-rug" src="{_uri("udaan_rug.webp")}" alt="">
  <img class="ud-lilies" src="{_uri("udaan_lilies.webp")}" alt="">
  <div class="ud-cat" aria-hidden="true">
    <img src="{_uri("udaan_cat.png")}" alt="">
    <span class="ud-eye" style="left:13.99%;top:61.50%;width:4.94%"><i></i></span>
    <span class="ud-eye" style="left:13.57%;top:77.19%;width:4.55%"><i></i></span>
  </div>
  <div class="ud-words"><h1>Udaan</h1><p>Your Hustle. Your Credit. Your Udaan.</p></div>
  <p class="ud-hint">Scroll for our story ↓</p>
</div>
<div class="ud-story">{lines}</div>
<script>
// Waits on the artwork, then lights one word at a time and follows it down.
// Scrolling by hand pauses the following for a few seconds.
if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {{
  const words = [...document.querySelectorAll(".ud-story span")];
  let i = 0, hands = 0;
  ["wheel", "touchstart", "keydown"].forEach(e =>
    addEventListener(e, () => hands = Date.now(), {{ passive: true }}));
  const step = () => {{
    const w = words[i++];
    if (!w) return;
    w.classList.add("on");
    if (Date.now() - hands > 4000)
      w.parentElement.scrollIntoView({{ behavior: "smooth", block: "center" }});
    setTimeout(step, w === w.parentElement.lastElementChild ? 750 : 260);
  }};
  setTimeout(step, 3500);
}}
</script>"""


PAGE_CSS = """<style>
header[data-testid="stHeader"] { display: none; }
.st-key-ud_frame iframe { position: fixed; inset: 0; width: 100vw; height: 100vh !important; border: 0; z-index: 1; }
.st-key-ud_start { position: fixed; left: 50%; transform: translateX(-50%); bottom: 4vh; z-index: 5; width: auto !important; }
.st-key-ud_start button { background: #F7E9CF; color: #5C0F1F; border: 0; border-radius: 999px;
  padding: 12px 54px; box-shadow: 0 8px 24px rgba(0,0,0,.55); }
.st-key-ud_start button p { font-size: 1.25rem; font-weight: 700; }
.st-key-ud_start button:hover { background: #fff; color: #5C0F1F; }
.st-key-ud_start button:focus-visible { outline: 3px solid #fff; outline-offset: 3px; }
</style>"""


def gate() -> None:
    """Shows the opening screen until Start is pressed."""
    # returning from Google starts a new session; don't replay the opening
    if st.session_state.get("splash_shown") or getattr(st.user, "is_logged_in", False):
        return
    st.html(PAGE_CSS)
    with st.container(key="ud_frame"):
        st.iframe(_markup(), height=700)
    with st.container(key="ud_start"):
        st.button("Start", key="splash_enter",
                  on_click=lambda: st.session_state.update(splash_shown=True))
    st.stop()
