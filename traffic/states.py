from aiogram.fsm.state import State, StatesGroup


class AddAccount(StatesGroup):
    phone = State()
    api = State()
    code = State()
    password = State()


class ParseCfg(StatesGroup):
    chat = State()
    limit = State()
    period = State()
    account = State()


class MailCfg(StatesGroup):
    text = State()
    users = State()
    delays = State()
    batch = State()
    account = State()


class EditBase(StatesGroup):
    delays = State()
