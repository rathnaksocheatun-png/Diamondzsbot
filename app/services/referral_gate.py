"""Referral approval gate.

A customer must (1) register on the partner website, (2) type their website
username in the Mini App, (3) wait for an admin to press Approve. Only then do
they see their referral link, and only then do their friends earn them rewards.

status: none -> pending -> approved | rejected -> (apply again) -> pending ...

Put this file in:  app/services/referral_gate.py
"""
import logging
import os
import re
import sqlite3

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.utils.formatting import esc

log = logging.getLogger("diamond_zs")

SITE_URL = os.getenv("REFERRAL_SITE_URL", "https://dmzsbot4work.vercel.app").strip()
MAX_ATTEMPTS = 3                                  # how many times one customer may apply
_USERNAME_RE = re.compile(r"^[^\s<>\"'`]{3,32}$")  # no spaces / HTML characters, 3-32 long
DEFAULT_REJECT_REASON = "Username not found on the website"

MSG = {
    "approved": {
        "km": "✅ Admin បានអនុម័តហើយ! បើក Mini App → អញ្ជើញមិត្តភក្ដិ ដើម្បីមើល Link របស់អ្នក។",
        "en": "✅ Approved! Open the Mini App → Invite friends to see your link.",
    },
    "rejected": {
        "km": "❌ សំណើរបស់អ្នកមិនត្រូវបានអនុម័តទេ។\nមូលហេតុ: {reason}\nអ្នកអាចដាក់ពាក្យម្តងទៀតបាន។",
        "en": "❌ Your request was not approved.\nReason: {reason}\nYou can apply again.",
    },
}


def normalize(raw: str):
    """Clean what the customer typed. Returns None when it is not acceptable."""
    value = (raw or "").strip()
    return value if _USERNAME_RE.match(value) else None


def _is_link(value) -> bool:
    return isinstance(value, str) and "ref_" in value and "t.me" in value


def strip_link(data):
    """Remove every referral link (also the share-URL form) from a JSON-like structure."""
    if isinstance(data, dict):
        return {k: strip_link(v) for k, v in data.items() if not _is_link(v)}
    if isinstance(data, list):
        return [strip_link(v) for v in data if not _is_link(v)]
    return data


async def get_state(db, tg_id: int) -> dict:
    row = await db.fetchone(
        "SELECT referral_status, web_username, referral_reject_reason, referral_attempts "
        "FROM users WHERE telegram_id = ?", (tg_id,))
    status = row["referral_status"] if row else "none"
    attempts = row["referral_attempts"] if row else 0
    return {
        "status": status,
        "web_username": (row["web_username"] if row else None) or "",
        "reject_reason": (row["referral_reject_reason"] if row else None) or "",
        "attempts_left": max(MAX_ATTEMPTS - attempts, 0),
        "site_url": SITE_URL,
    }


async def is_approved(db, user_id: int) -> bool:
    """For reward code: user_id is users.id (NOT the Telegram id)."""
    row = await db.fetchone("SELECT referral_status FROM users WHERE id = ?", (user_id,))
    return bool(row and row["referral_status"] == "approved")


async def apply(db, tg_id: int, raw_username: str):
    """Customer submits the website username. Returns (code, user_row_or_None)."""
    username = normalize(raw_username)
    if username is None:
        return "invalid_username", None
    try:
        async with db.transaction() as conn:
            cur = await conn.execute(
                "SELECT id, full_name, username, language, referral_status, referral_attempts "
                "FROM users WHERE telegram_id = ?", (tg_id,))
            user = await cur.fetchone()
            if user is None:
                return "no_user", None
            if user["referral_status"] == "pending":
                return "already_pending", None
            if user["referral_status"] == "approved":
                return "already_approved", None
            if user["referral_attempts"] >= MAX_ATTEMPTS:
                return "too_many", None
            cur = await conn.execute(
                "SELECT 1 FROM users WHERE lower(web_username) = lower(?) AND id != ? "
                "AND referral_status IN ('pending', 'approved')", (username, user["id"]))
            if await cur.fetchone() is not None:
                return "username_taken", None
            await conn.execute(
                "UPDATE users SET referral_status = 'pending', web_username = ?, "
                "referral_reject_reason = NULL, referral_attempts = referral_attempts + 1 "
                "WHERE id = ?", (username, user["id"]))
            info = dict(user)
            info["web_username"] = username
            return "ok", info
    except sqlite3.IntegrityError:               # the unique index caught a race
        return "username_taken", None


async def decide(db, tg_id: int, approve: bool, reason: str = ""):
    """Admin decision. Returns (code, user_row_or_None); code is ok | not_pending | no_user."""
    async with db.transaction() as conn:
        cur = await conn.execute(
            "SELECT id, full_name, username, language, referral_status, web_username "
            "FROM users WHERE telegram_id = ?", (tg_id,))
        user = await cur.fetchone()
        if user is None:
            return "no_user", None
        if user["referral_status"] != "pending":
            return "not_pending", dict(user)
        if approve:
            await conn.execute(
                "UPDATE users SET referral_status = 'approved', referral_reject_reason = NULL "
                "WHERE id = ?", (user["id"],))
        else:
            await conn.execute(
                "UPDATE users SET referral_status = 'rejected', referral_reject_reason = ? "
                "WHERE id = ?", (reason or DEFAULT_REJECT_REASON, user["id"]))
        return "ok", dict(user)


def admin_text(tg_id: int, info: dict) -> str:
    who = esc(info.get("full_name") or "")
    if info.get("username"):
        who += f" (@{esc(info['username'])})"
    return (f"🆕 <b>សំណើ Referral</b>\n"
            f"👤 {who}\n"
            f"🆔 Telegram ID: <code>{tg_id}</code>\n"
            f"🌐 Website username: <code>{esc(info['web_username'])}</code>")


def admin_kb(tg_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Approve", callback_data=f"refok:{tg_id}", style="success"),
        InlineKeyboardButton(text="❌ Reject", callback_data=f"refno:{tg_id}", style="danger"),
    ]])


def user_text(kind: str, language: str, **kw) -> str:
    lang = language if language in ("km", "en") else "km"
    return MSG[kind][lang].format(**kw)
