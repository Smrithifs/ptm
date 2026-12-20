"""Look and feel shared by every screen.

The visual idea is the bahi-khata: a red cloth cover for the app's own chrome,
blue ballpoint ink for money that is proven, and hatching for money that is
only claimed. Colour always means "how well supported is this figure".
"""
from __future__ import annotations

import re
from html import escape

import streamlit as st

CLOTH = "#8E1B2E"      # brand, primary action
PROVEN = "#2746A6"     # platform-verified
PAPER = "#6C8AE0"      # supported by a document
CLAIM = "#A9B0C0"      # merchant's word only (always hatched)
INK = "#FFFFFF"
MUTED = "#B0B0B0"

FONT = "'Anek Latin','Anek Devanagari','Anek Kannada','Hind Madurai',system-ui,sans-serif"

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Anek+Latin:wght@400;500;600;700&family=Anek+Devanagari:wght@400;600&family=Anek+Kannada:wght@400;600&family=Hind+Madurai:wght@400;500;600;700&display=swap');
.stApp, .stApp p, .stApp li, .stApp label, .stApp input, .stApp textarea,
.stApp button, .stApp h1, .stApp h2, .stApp h3, .stApp h4 { font-family: FONT; }
.stApp [data-testid="stIconMaterial"] { font-family: 'Material Symbols Rounded'; }
[data-testid="stMainBlockContainer"] { max-width: 1240px; padding-top: 1.25rem; padding-bottom: 4rem; }
[data-testid="stHeader"] { background: transparent; }
.stApp h2 { font-size: 1.5rem; font-weight: 650; letter-spacing: -.01em; padding: .25rem 0; }
.stApp h3 { font-size: 1.15rem; font-weight: 650; padding: .2rem 0; }

/* cover: cloth with a stitched spine */
.bc-cover { background: #8E1B2E; color: #fff; border-radius: 10px; padding: 18px 24px 18px 44px;
  position: relative; display: flex; justify-content: space-between; align-items: center; gap: 24px; flex-wrap: wrap; }
.bc-cover::before { content: ""; position: absolute; left: 20px; top: 10px; bottom: 10px;
  border-left: 2px dashed rgba(255,255,255,.6); }
.bc-name { font-size: 1.75rem; font-weight: 700; line-height: 1.1; letter-spacing: -.015em; }
.bc-tag { font-size: 1rem; color: #F6DDE1; margin-top: 3px; }
.bc-mode { font-size: .875rem; color: #fff; border: 1px solid rgba(255,255,255,.5); border-radius: 6px; padding: 5px 11px; }

.stApp { background: radial-gradient(60% 38% at 0% 0%, rgba(255,106,24,.30), transparent 70%),
  radial-gradient(60% 40% at 100% 100%, rgba(255,70,30,.28), transparent 70%), #000; background-attachment: fixed; }
.st-key-signin, .st-key-talk, .st-key-proof, .st-key-docs, .st-key-decide, .st-key-sheet {
  background: #1A1A1A; border: 1px solid #8E1B2E; border-radius: 10px; padding: 20px 22px; }

/* conversation */
.bc-log { display: flex; flex-direction: column; gap: 8px; }
.bc-said { display: grid; grid-template-columns: 1fr auto; gap: 2px 16px; font-size: .95rem;
  padding: 7px 0; border-bottom: 1px solid #8E1B2E; }
.bc-said span { color: #B0B0B0; } .bc-said b { font-weight: 600; text-align: right; }
.bc-q { font-size: 1.7rem; font-weight: 600; line-height: 1.3; letter-spacing: -.01em; margin: 4px 0 6px; text-wrap: balance; }
.bc-why { background: #8E1B2E; color: #FFF4DC; border-radius: 8px; padding: 9px 13px; font-size: .95rem; margin-bottom: 8px; }

/* proof bar */
.bc-claim { font-size: 1.45rem; font-weight: 600; line-height: 1.3; letter-spacing: -.01em; margin: 0 0 14px; text-wrap: balance; }
.bc-bar { display: flex; gap: 2px; height: 46px; border-radius: 6px; overflow: hidden; background: #1A1A1A; }
.bc-bar i { display: block; min-width: 3px; transition: flex-grow .5s ease; }
.bc-proven { background: #2746A6; } .bc-paper { background: #6C8AE0; }
.bc-word { background: repeating-linear-gradient(135deg, #A9B0C0 0 2px, #1A1A1A 2px 8px); box-shadow: inset 0 0 0 1px #A9B0C0; }
.bc-key { display: flex; flex-wrap: wrap; gap: 10px 28px; margin-top: 12px; }
.bc-key div { display: grid; grid-template-columns: 14px auto; gap: 0 8px; align-items: center; }
.bc-key i { width: 14px; height: 14px; border-radius: 3px; display: block; }
.bc-key b { font-size: 1.15rem; font-weight: 650; font-variant-numeric: tabular-nums; }
.bc-key span { grid-column: 2; color: #B0B0B0; font-size: .9rem; }

/* khata page: ruled lines, red margin */
.bc-khata { background: repeating-linear-gradient(#1A1A1A 0 37px, #2A2A3A 37px 38px); border: 1px solid #8E1B2E;
  border-radius: 10px; position: relative; padding: 0 20px 0 54px; overflow: hidden; }
.bc-khata::before { content: ""; position: absolute; left: 38px; top: 0; bottom: 0; border-left: 1.5px solid #D98C97; }
.bc-khata div { display: flex; justify-content: space-between; gap: 16px; height: 38px; line-height: 38px; white-space: nowrap; }
.bc-khata div span:first-child { overflow: hidden; text-overflow: ellipsis; }
.bc-khata b, .bc-khata span:last-child { font-variant-numeric: tabular-nums; }
.bc-khata .total { font-weight: 700; } .bc-khata .head { color: #B0B0B0; }

.bc-range { font-size: 2.3rem; font-weight: 700; line-height: 1.1; letter-spacing: -.02em; font-variant-numeric: tabular-nums; }
.bc-sub { color: #B0B0B0; font-size: .95rem; line-height: 1.45; }
.bc-rows { border-top: 1px solid #8E1B2E; }
.bc-row { display: grid; grid-template-columns: 190px 150px 1fr; gap: 16px; padding: 11px 0; border-bottom: 1px solid #8E1B2E; align-items: baseline; }
.bc-row .state { font-weight: 650; } .bc-row .why { color: #B0B0B0; }
.bc-state-warn { color: #FFB800; } .bc-state-bad { color: #FF4C4C; } .bc-state-ok { color: #4CAF50; }
.bc-issue { border: 1px solid #8E1B2E; background: #1A1A1A; border-radius: 10px; padding: 15px 18px; margin-bottom: 10px; }
.bc-issue h4 { margin: 0 0 4px; padding: 0; font-size: 1.05rem; font-weight: 650; }
.bc-issue p { margin: 0; color: #E0E0E0; }
.bc-change { display: grid; grid-template-columns: 1fr 150px 24px 150px; gap: 12px; padding: 10px 0; border-bottom: 1px solid #8E1B2E; align-items: baseline; }
.bc-change .n { text-align: right; font-variant-numeric: tabular-nums; } .bc-change .now { font-weight: 650; text-align: left; }
.bc-change.flat { color: #B0B0B0; }
@media (max-width: 720px) { .bc-row { grid-template-columns: 1fr; gap: 2px; } .bc-change { grid-template-columns: 1fr 1fr; }
  .bc-change span:nth-child(3) { display: none; } .bc-change .n { text-align: left; } .bc-q { font-size: 1.4rem; }
  .bc-khata div { font-size: .88rem; } }
@media (prefers-reduced-motion: reduce) { .bc-bar i { transition: none; } }
</style>
""".replace("FONT", FONT)


def inr(value) -> str:
    """Rupees with Indian digit grouping: 200000 -> ₹2,00,000."""
    if value is None:
        return "Not known"
    n = int(round(value))
    s = str(abs(n))
    if len(s) > 3:
        s = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", s[:-3]) + "," + s[-3:]
    return ("−" if n < 0 else "") + "₹" + s


def indian(text: str) -> str:
    """Regroup any ₹ figure inside engine-written text."""
    return re.sub(r"₹(\d[\d,]*\d|\d)",
                  lambda m: inr(int(m.group(1).replace(",", ""))), text or "")


def text(value) -> str:
    """Engine or user text, regrouped and safe to place inside HTML."""
    return escape(indian(str(value)))


def html(markup: str) -> None:
    st.html(markup)


def cover(mode_label: str, tagline: str = "Your Hustle. Your Credit. Your Udaan.") -> None:
    st.html(CSS)
    html(f'<div class="bc-cover"><div><div class="bc-name">Udaan</div>'
         f'<div class="bc-tag">{escape(tagline)}</div></div>'
         + (f'<div class="bc-mode">{escape(mode_label)}</div>' if mode_label else "") + '</div>')
