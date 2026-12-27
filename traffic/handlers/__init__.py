from aiogram import Router

from .common import router as common_router
from .accounts import router as accounts_router
from .parse import router as parse_router
from .mail import router as mail_router
from .fallback import router as fallback_router

router = Router(name="root")
router.include_router(common_router)
router.include_router(accounts_router)
router.include_router(parse_router)
router.include_router(mail_router)
router.include_router(fallback_router)
