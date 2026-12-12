import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone

from aiogram import Bot, Dispatcher, F, Router, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import (
    ChatJoinRequest,
    LabeledPrice,
    PreCheckoutQuery,
)

from sqlalchemy import BigInteger, DateTime, Index, UniqueConstraint, delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from config import (
    TOKEN,
    SUPER_ADMIN_IDS,
    ID_CHAT,
    PROVIDER_TOKEN,
    LINK,
    DATABASE_URL
)



logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(name)s - %(message)s",
)


class Base(DeclarativeBase):
    pass


class UserPremium(Base):
    __tablename__ = "user_premiums"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    premium_until: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("user_id", "channel_id", name="uq_user_channel"),
        Index("ix_channel_premium_until", "channel_id", "premium_until"),
    )




# pool_pre_ping=True автоматически переподключается к БД при обрыве соединения
engine = create_async_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    pool_recycle=1800,
)
async_session = async_sessionmaker(engine, expire_on_commit=False)

router = Router()


@router.chat_join_request()
async def handle_join_request(update: ChatJoinRequest):
    user_id = update.from_user.id
    chat_id = update.chat.id

    async with async_session() as session:
        now = datetime.now(timezone.utc)
        stm = select(UserPremium.user_id).where(
            UserPremium.user_id == user_id,
            UserPremium.channel_id == chat_id,
            UserPremium.premium_until > now,
        )
        active_sub = await session.scalar(stm)

    logging.info(f"Новая заявка от {update.from_user.full_name} (ID: {user_id})")

    if active_sub:
        await update.approve()
        try:
            await update.bot.send_message(user_id, "Ваша заявка в канал одобрена!")
        except Exception:
            logging.warning(f"Не удалось отправить ЛС пользователю {user_id}")
    else:
        await update.decline()



async def auto_kick(bot: Bot) -> str:
    async with async_session() as session:
        now = datetime.now(timezone.utc)
        stm = select(UserPremium.id, UserPremium.user_id, UserPremium.channel_id).where(
            UserPremium.premium_until < now
        )
        result = await session.execute(stm)
        expired_rows = result.all()

    success_count = 0
    fail_count = 0
    kicked_record_ids = []

    for record_id, user_id, channel_id in expired_rows:
        try:
            await bot.ban_chat_member(chat_id=channel_id, user_id=user_id)
            await bot.unban_chat_member(
                chat_id=channel_id, user_id=user_id, only_if_banned=True
            )
            kicked_record_ids.append(record_id)
            success_count += 1
            await asyncio.sleep(0.05)
        except Exception as e:
            logging.error(f"Не удалось кикнуть {user_id} из {channel_id}: {e}")
            fail_count += 1

    if kicked_record_ids:
        async with async_session.begin() as session:
            await session.execute(
                delete(UserPremium).where(UserPremium.id.in_(kicked_record_ids))
            )

    return f"Успешных удалений: {success_count}\nНеуспешных удалений: {fail_count}"


@router.message(Command("start"))
async def start_hel(message: types.Message):
    await message.answer(
        f"{LINK}\nПриветствуем в боте!\nКупить подписку на канал: /buy",
        parse_mode=None,
    )


@router.message(Command("buy"))
async def send_payment_invoice(message: types.Message):
    chat_id = message.chat.id
    payload_id = f"premium_30d_{chat_id}_{int(time.time())}"

    await message.bot.send_invoice(
        chat_id=chat_id,
        title="Подписка на ТГК",
        description="Возможность просматривать закрытый канал",
        provider_token=PROVIDER_TOKEN,
        currency="RUB",
        prices=[
            LabeledPrice(label="Премиум подписка", amount=50000),  # 500.00 RUB
        ],
        start_parameter="premium_pay",
        payload=payload_id,
        need_email=True,
        send_email_to_provider=True
    )


@router.pre_checkout_query()
async def process_pre_checkout_query(pre_checkout_query: PreCheckoutQuery):
    await pre_checkout_query.answer(ok=True)


@router.message(F.successful_payment)
async def successful_payment(message: types.Message):
    payment_info = message.successful_payment
    tg_id = message.from_user.id
    channel_id = ID_CHAT

    try:
        now = datetime.now(timezone.utc)
        new_until = now + timedelta(days=30)

        async with async_session.begin() as session:
            # Атомарный UPSERT для PostgreSQL: защищает от дублей и гонки запросов
            stmt = pg_insert(UserPremium).values(
                user_id=tg_id,
                channel_id=channel_id,
                premium_until=new_until,
            )

            # Если запись уже есть: берем максимум из текущей даты окончания и NOW(), прибавляем 30 дней
            stmt = stmt.on_conflict_do_update(
                constraint="uq_user_channel",
                set_={
                    "premium_until": text(
                        "GREATEST(user_premiums.premium_until, NOW()) + INTERVAL '30 days'"
                    )
                },
            ).returning(UserPremium.premium_until)

            result = await session.execute(stmt)
            premium_until = result.scalar_one()

        amount_rub = payment_info.total_amount // 100
        await message.answer(
            f"✅ <b>Оплата успешно принята!</b>\n"
            f"💳 Сумма: {amount_rub} руб.\n"
            f"⏳ Ваша подписка доступна до: {premium_until.strftime('%d.%m.%Y %H:%M')} UTC\n"
            f"🔗 Ссылка на тгк: {LINK}",
            parse_mode=ParseMode.HTML,
        )
        logging.info(f"✅ Telegram ID {tg_id} успешно купил/продлил подписку.")

    except Exception as e:
        logging.exception(f"❌ Ошибка при начислении подписки юзеру {tg_id}: {e}")
        await message.answer(
            "⚠️ Оплата прошла, но возникла ошибка при активации. Пожалуйста, напишите администратору."
        )


async def check_expired_premiums(bot: Bot):
    while True:
        try:
            await auto_kick(bot)
        except Exception as e:
            logging.error(f"Ошибка в фоновой задаче: {e}")
        await asyncio.sleep(3600)


async def main():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    bot = Bot(
        token=TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()
    dp.include_router(router)

    task = asyncio.create_task(check_expired_premiums(bot))

    try:
        logging.info("🚀 Бот успешно запущен и готов к работе!")
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    finally:
        task.cancel()
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logging.info("Бот остановлен.")
