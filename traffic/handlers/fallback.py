from aiogram import Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from utils import IsAdmin

router = Router(name="fallback")
router.message.filter(IsAdmin())


@router.message(StateFilter("*"))
async def fsm_fallback(m: Message, state: FSMContext):
    if await state.get_state():
        await m.answer("Отправьте текст или /cancel.")
