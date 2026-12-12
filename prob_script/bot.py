import asyncio
import logging


# Импортируем функции запуска базы данных и клиент Redis
from database import init, create, db_pool, r, check_redis, del_redis

# Импортируем готовые Middlewares и Фильтры безопасности из security.py
from security import (
    AuthMiddleware,
    ThrottlingMiddleware
)

from aiogram.fsm.state import any_state


from handlers import (
    dp,
    bot,
    logout_tasks,
    _logout_task,
    cons
)


async def restore_on_startup():
    logging.info("⏳ Начало восстановления таймеров автовыхода после перезапуска...")
    count = 0
    try:
        async for key in r.scan_iter("fernet:*"):
            try:
                key_str = key if isinstance(key, str) else key.decode('utf-8')
                tg_id = int(key_str.split(":")[1])

                if tg_id not in logout_tasks:
                    task = asyncio.create_task(
                        _logout_task(tg_id, tg_id)
                    )
                    logout_tasks[tg_id] = task
                    count += 1
            except Exception as item_err:
                logging.error(
                    f"Ошибка восстановления таймера для ключа {key}: {item_err}"
                )

        logging.info(
            f"✅ Восстановление завершено! Перезапущено таймеров: {count}"
        )
    except Exception as e:
        logging.error(f"Критическая ошибка при старте таймеров: {e}")


async def main():
    global db_pool
    await init()
    await create()
    await cons()
    await restore_on_startup()

    # 1. Глобальные фильтры состояний (разрешаем работу во всех стейтах по умолчанию)
    dp.message.filter(any_state)
    dp.callback_query.filter(any_state)

    # 2. Подключение мидлварей флуд-контроля (Throttling) через .register()
    dp.message.middleware.register(ThrottlingMiddleware(limit=1))
    dp.callback_query.middleware.register(ThrottlingMiddleware(limit=1))

    # 3. Подключение мидлварей авторизации (Auth) через .register()
    dp.message.middleware.register(AuthMiddleware())
    dp.callback_query.middleware.register(AuthMiddleware())

    logging.info("🚀 Бот успешно подключен к PostgreSQL и готов к работе!")
    
    try:
        # Запуск получения обновлений (Long Polling)
        await dp.start_polling(bot)
    finally:
        # Корректное закрытие сессии бота и пула базы данных при выключении
        await bot.session.close()
        if db_pool:
            await db_pool.close()
            logging.info("💾 Пул соединений с PostgreSQL успешно закрыт.")


if __name__ == "__main__":
    asyncio.run(main())
