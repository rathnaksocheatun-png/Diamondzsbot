"""Admin buttons for referral requests: Approve / Reject.

Put this file in:  app/handlers/referral_admin.py
"""
import logging

from aiogram import F, Router
from aiogram.types import CallbackQuery

from app.services import referral_gate
from app.utils.telegram import notify_user

log = logging.getLogger("diamond_zs")
router = Router(name="referral_admin")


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
