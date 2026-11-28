"""Admin buttons for referral requests: Approve / Reject.

Put this file in:  app/handlers/referral_admin.py
"""
import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.services import referral_gate
from app.utils.formatting import esc
from app.utils.telegram import notify_user

log = logging.getLogger("diamond_zs")
router = Router(name="referral_admin")
LIST_LIMIT = 20


@router.callback_query(F.data.regexp(r"^ref(ok|no):\d+$"))
async def on_decision(cb: CallbackQuery, db, settings, bot) -> None:
    if cb.from_user.id not in settings.admin_ids:
        await cb.answer("Admin only", show_alert=True)
        return
    action, raw_id = cb.data.split(":")
    tg_id = int(raw_id)
    approve = action == "refok"

    code, user = await referral_gate.decide(db, tg_id, approve)
    if code == "not_pending":
        await cb.answer("Already decided", show_alert=True)
        await _clear_buttons(cb)
        return
    if code != "ok":
        await cb.answer("User not found", show_alert=True)
        return

    admin_name = cb.from_user.full_name
    mark = "✅ Approved" if approve else "❌ Rejected"
    try:
        await cb.message.edit_text(f"{cb.message.html_text}\n\n{mark} by {admin_name}",
                                   reply_markup=None)
    except Exception:
        log.exception("Could not update the referral request message")
    await cb.answer(mark)

    try:                                         # tell the customer
        if approve:
            text = referral_gate.user_text("approved", user["language"])
        else:
            text = referral_gate.user_text("rejected", user["language"],
                                           reason=referral_gate.DEFAULT_REJECT_REASON)
        await notify_user(bot, tg_id, text)
    except Exception:
        log.exception("Could not notify the customer about the referral decision")


async def _clear_buttons(cb: CallbackQuery) -> None:
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


# ------------------------------------------------------------ view the requests
# /refreq  (or /referral_requests) shows a summary. An Admin-panel button can use
# callback_data="refls:summary" to show the same thing.

async def _counts(db) -> dict:
    rows = await db.fetchall(
        "SELECT referral_status AS s, COUNT(*) AS n FROM users "
        "WHERE referral_status != 'none' GROUP BY referral_status")
    return {r["s"]: r["n"] for r in rows}


async def _send_summary(target: Message, db) -> None:
    c = await _counts(db)
    text = ("🎁 <b>Referral requests</b>\n"
            f"⏳ Pending: <b>{c.get('pending', 0)}</b>\n"
            f"✅ Approved: <b>{c.get('approved', 0)}</b>\n"
            f"❌ Rejected: <b>{c.get('rejected', 0)}</b>")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"⏳ Pending ({c.get('pending', 0)})", callback_data="refls:pending")],
        [InlineKeyboardButton(text=f"✅ Approved ({c.get('approved', 0)})", callback_data="refls:approved"),
         InlineKeyboardButton(text=f"❌ Rejected ({c.get('rejected', 0)})", callback_data="refls:rejected")],
    ])
    await target.answer(text, reply_markup=kb)


@router.message(Command("refreq", "referral_requests"))
async def cmd_refreq(message: Message, db, settings) -> None:
    if message.from_user.id not in settings.admin_ids:
        return
    await _send_summary(message, db)


@router.callback_query(F.data.regexp(r"^refls:(summary|pending|approved|rejected)$"))
async def on_list(cb: CallbackQuery, db, settings) -> None:
    if cb.from_user.id not in settings.admin_ids:
        await cb.answer("Admin only", show_alert=True)
        return
    kind = cb.data.split(":")[1]
    if kind == "summary":
        await cb.answer()
        await _send_summary(cb.message, db)
        return

    rows = await db.fetchall(
        "SELECT telegram_id, full_name, username, web_username, referral_reject_reason "
        "FROM users WHERE referral_status = ? ORDER BY id DESC LIMIT ?", (kind, LIST_LIMIT))
    if not rows:
        await cb.answer("Nothing here yet", show_alert=True)
        return
    await cb.answer()

    if kind == "pending":                        # one message each, with Approve / Reject
        for r in reversed(rows):                 # oldest first
            await cb.message.answer(referral_gate.admin_text(r["telegram_id"], r),
                                    reply_markup=referral_gate.admin_kb(r["telegram_id"]))
        return

    icon = "✅" if kind == "approved" else "❌"
    lines = [f"{icon} <b>{kind.capitalize()}</b> (last {len(rows)})"]
    for r in rows:
        who = esc(r["full_name"] or "-") + (f" (@{esc(r['username'])})" if r["username"] else "")
        line = (f"• {who}\n   ID <code>{r['telegram_id']}</code> · "
                f"web <code>{esc(r['web_username'] or '-')}</code>")
        if kind == "rejected" and r["referral_reject_reason"]:
            line += f"\n   {esc(r['referral_reject_reason'])}"
        lines.append(line)
    await cb.message.answer("\n".join(lines))
