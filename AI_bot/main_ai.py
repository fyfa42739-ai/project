import asyncio
import asyncpg
import logging 
from openai import AsyncOpenAI
from cryptography.fernet import Fernet

# Импорты aiogram
from aiogram import Bot, Dispatcher, Router, types, F
# Добавлен фильтр StateFilter для проверки состояний FSM
from aiogram.filters import Command, CommandStart, StateFilter 
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import StatesGroup, State
# Добавлены все необходимые типы данных
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery 
from aiogram.utils.keyboard import InlineKeyboardBuilder
# Добавлены исключения для обработки ошибок рассылки телеграма
from aiogram.exceptions import TelegramRetryAfter, TelegramAPIError 

# Импорт конфигурации
from config import (
    TOKEN,
    KEY as key,
    PROV_TOKEN as provider_api,
    PG_USER as user,
    PG_PASSWORD as password,
    PG_DATABASE as database,
    PG_HOST as host,
    PG_PORT as port,
    SUPER_ADMIN_IDS as admins
)


logging.basicConfig(level=logging.INFO)


client = AsyncOpenAI(
    base_url="https://openrouter.ai/api/v1", 
    api_key=provider_api
)



async def init():
    global db_pool
    db_pool = await asyncpg.create_pool(
        host=host,
        port=port,
        database=database,
        user=user,
        password=password,
        min_size=1,
        max_size=10,
        timeout=60.0
    )

class AuthStates(StatesGroup):
    choosing_role = State()
    working_with_ai = State()
    watting_mms = State()  # Добавьте это состояние для рассылки

class BotStates(StatesGroup):
    choosing_role = State()  # Ожидание выбора роли
    working_with_ai = State()  # Активный диалог с ИИ

    

async def create():
    async with db_pool.acquire() as conn:
        await conn.execute("""
        CREATE TABLE IF NOT EXISTS user_messages (
            id SERIAL PRIMARY KEY,
            user_id BIGINT NOT NULL,
            message_text TEXT NOT NULL,
            user_role VARCHAR(50) NOT NULL,
            created_at TIMESTAMP DEFAULT NOW()  -- Автоматически сохраняет дату и время
        );
        """)
        await conn.execute("""
        ALTER TABLE user_messages 
        ADD COLUMN IF NOT EXISTS created_at TIMESTAMP DEFAULT NOW();
        """)

        await conn.execute("""
        CREATE TABLE IF NOT EXISTS user_roles (
            id SERIAL PRIMARY KEY,
            user_id BIGINT NOT NULL,
            user_role VARCHAR(50) NOT NULL
        );
        """)
    print("🗄️ Таблицы PostgreSQL проверены/созданы!")










async def ask_ai_with_history(history_list: list):
    try:
        response = await client.chat.completions.create(
            # 📌 Меняем модель на бесплатную Ling 3.1 Flash
            model="openrouter/free",
            messages=history_list,
            temperature=0.7
        )        

        return response.choices[0].message.content
    
    except AsyncOpenAI.PermissionDeniedError as e:
        print(f"Ошибка 403: Доступ ограничен. Проверьте VPN/прокси или регион аккаунта.")

    except AsyncOpenAI.NotFoundError as e:
        print(f"Ошибка 404: Модель или эндпоинт не найдены. Проверьте имя модели.")

    except AsyncOpenAI.APIError as e:
        print(f"Произошла ошибка OpenAI API (Код статуса: {e.status_code}): {e.message}")

    except AsyncOpenAI.APIConnectionError as e:
        print("Не удалось связаться с сервером OpenAI. Проверьте интернет-соединение.")

    except Exception as e:
        print(f"❌ Произошла ошибка в ask_ai_with_history: {e}")
        return "Произошла ошибка при генерации ответа."



    



async def encrypt_text(text: str):
    if not text or str(text).strip() == "":
        return ""
        
    f = Fernet(key.encode())
    return f.encrypt(str(text).encode('utf-8')).decode('utf-8')


async def decrypt_text(encrypted_text: str):
    if not encrypted_text or str(encrypted_text).strip() == "":
        return "[Пустое сообщение]"
        
    try:
        f = Fernet(key.encode())
        return f.decrypt(encrypted_text.encode('utf-8')).decode('utf-8')
    except Exception as e:
        # На случай, если в базе лежит НЕзашифрованный старый текст, чтобы бот не падал
        print(f"⚠️ Ошибка дешифрования (возможно, текст не зашифрован): {e}")
        return str(encrypted_text) 





async def get_chat_history(user_id: int, character_prompt: str):
    async with db_pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT message_text, user_role FROM user_messages WHERE user_id = $1 ORDER BY id DESC LIMIT 20", 
            user_id
        )
        
    history = [{
        "role": "system",
        "content": character_prompt
    }]
    
    # Разворачиваем строки из БД, чтобы они шли от старых к новым
    for row in reversed(rows):
        decrypted_text = await decrypt_text(row['message_text'])
        
        # 2. Приводим роль к стандарту OpenAI
        db_role = row['user_role']
        if db_role == "model":
            openai_role = "assistant"
        elif db_role == "user":
            openai_role = "user"
        else:
            openai_role = "assistant" # На случай, если у вас там уже записано что-то другое
        
        # Собираем структуру, идеальную для openai-python v1.0.0+
        history.append({
            "role": openai_role,
            "content": decrypted_text
        })
        
    return history




async def save_message_to_db(user_id: int, text: str, role: str):
    en_text = await encrypt_text(text)
    async with db_pool.acquire() as conn:
        await conn.execute("INSERT INTO user_messages (user_id, message_text, user_role) VALUES ($1, $2, $3)", user_id, en_text, role)






router = Router()

@router.message(F.text == '/clear')
async def cmd_clear_history(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    async with db_pool.acquire() as conn:
        # Полностью удаляем старые логи переписки этого юзера
        await conn.execute("DELETE FROM user_messages WHERE user_id = $1", user_id)
    await message.answer("🧹 **История вашего диалога успешно очищена!** Теперь контекст чист.")

@router.message(CommandStart())
async def cmd_start(message: types.Message, state: FSMContext):
    # Очищаем всё старое при старте
    await state.clear()
    
    user_name = message.from_user.first_name
    welcome_text = (
        f"👋 **Привет, {user_name}!**\n\n"
        f"Я твой продвинутый ИИ-ассистент. Я умею адаптироваться под разные задачи. "
        f"Для начала работы выбери мою **роль**, которая тебе подходит больше всего:"
    )
    
    kb = InlineKeyboardBuilder()
    kb.button(text="🤖 Универсальный Помощник", callback_data="set_role_assistant")
    kb.button(text="📝 Копирайтер / Переводчик", callback_data="set_role_writer")
    kb.button(text="💻 Наставник по коду", callback_data="set_role_coder")
    kb.adjust(1)
    
    # Отправляем сообщение, состояние здесь ставить НЕ НАДО, чтобы текстовый хендлер ИИ работал сразу
    await message.answer(welcome_text, reply_markup=kb.as_markup(), parse_mode="Markdown")


# Хендлер без фильтра BotStates — сработает на кнопку в любой момент времени
@router.callback_query(lambda c: c.data and c.data.startswith("set_role_"))
async def process_role_choice(callback: types.CallbackQuery, state: FSMContext):
    # На всякий случай полностью чистим стейт, чтобы ИИ хендлер читал обычный текст
    await state.clear()
    
    chosen_role = callback.data.replace("set_role_", "")
    user_id = callback.from_user.id
    
    # Пишем роль в БД в вашем формате
    async with db_pool.acquire() as conn:
        await conn.execute("DELETE FROM user_roles WHERE user_id = $1", user_id)
        await conn.execute("INSERT INTO user_roles (user_id, user_role) VALUES ($1, $2)", user_id, chosen_role)
    
    role_names = {
        "assistant": "Универсального Помощника",
        "writer": "Копирайтера / Переводчика",
        "coder": "Наставника по коду"
    }
    
    await callback.message.edit_text(
        f"✅ **Роль успешно выбрана!**\n\n"
        f"Теперь я работаю в режиме **{role_names.get(chosen_role)}**.\n"
        f"Напиши мне что-нибудь, и мы начнем диалог! 🚀",
        parse_mode="Markdown"
    )
    await callback.answer()







@router.message(Command("admin_panel"))
async def admin_panel(message: types.Message):
    user_id = message.from_user.id
    # Проверяем, является ли пользователь администратором (можно добавить проверку по ID)
    if user_id not in admins:  # Замените на ваш ID администратора
        await message.answer("❌ У вас нет доступа к этой команде.")
        return


    inline_kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Посчитать пользователей", callback_data="count_users"),
            InlineKeyboardButton(text="Рассылка", callback_data="mass_broadcast")
        ]
        ])


    await message.answer("Выберите действие:", reply_markup=inline_kb)

    


@router.callback_query(F.data == "count_users")
async def handle_count_users_callback(callback: CallbackQuery):
    async with db_pool.acquire() as conn:
        user_count = await conn.fetchval("SELECT count(DISTINCT user_id) FROM user_messages WHERE created_at >= now() - INTERVAL '1 day'")
    await callback.answer()

    
    await callback.message.edit_text(
        text=f"📊 Количество пользователей за 24 часа: {user_count}",
        reply_markup=None # убираем кнопку после нажатия, если она больше не нужна
    )




@router.callback_query(F.data == "mass_broadcast")
async def handle_broadcast_callback(callback: types.CallbackQuery, state: FSMContext):
    await state.set_state(AuthStates.watting_mms)
    await callback.message.answer("📢 Введите текст для рассылки всем пользователям. После ввода текста нажмите 'Отправить' или отправьте сообщение.")

@router.message(StateFilter(AuthStates.watting_mms), F.text)
async def mailing(message: types.Message, state: FSMContext):
    if message.text.startswith("/"):
        await state.clear()
        await message.answer("❌ Рассылка отменена.")
        return

    broadcast_text = message.text
    await state.clear()
    
    status_message = await message.answer("⏳ Рассылка началась...")
    
    # Запускаем отправку
    success, errors = await start_mass_broadcast(broadcast_text)
    
    # Выводим результат
    await status_message.edit_text(
        f"✅ **Рассылка завершена!**\n\n"
        f"👤 Успешно доставлено: **{success}**\n"
        f"❌ Не удалось (блок/ошибки): **{errors}**",
        parse_mode="Markdown"
    )


async def start_mass_broadcast(text: str):
  # 1. Получаем список ВСЕХ user_id из базы данных
    async with db_pool.acquire() as conn:
        rows = await conn.fetch("SELECT DISTINCT user_id FROM user_messages")
    # Превращаем результат в обычный список чисел [123, 456, 789]
        user_ids = [row["user_id"] for row in rows]

    success_count = 0
    error_count = 0

    logging.info(f"Начало рассылки для {len(user_ids)} пользователей...")

    for user_id in user_ids:
        try:
            print(user_id)
            await bot.send_message(chat_id=user_id, text=text)
            success_count += 1

            await asyncio.sleep(0.05)

        except TelegramRetryAfter as e:
            logging.warning(f"Превышен лимит флуда. Спим {e.retry_after} сек.")
            await asyncio.sleep(e.retry_after)

        except Exception:
            error_count += 1

        except TelegramAPIError:
            logging.error(f"Не удалось отправить сообщение пользователю {user_id}")
            error_count += 1
    
    logging.info(f"Рассылка завершена. Успешно: {success_count}, Ошибок: {error_count}")
    return success_count, error_count




@router.message(F.text, ~F.text.startswith('/'))
async def main_ai_func(message: types.Message):
    text = message.text
    id = message.from_user.id
    
    async with db_pool.acquire() as conn:
        character_prompt = await conn.fetchval("SELECT user_role FROM user_roles WHERE user_id = $1", id)
    
    if character_prompt == "writer":
        system_prompt = "Ты профессиональный копирайтер и переводчик. Пиши тексты красиво, грамотно и переводи максимально точно."
    elif character_prompt == "coder":
        system_prompt = "Ты опытный программист и ментор по коду. Отвечай лаконично, давай примеры кода и объясняй сложные вещи простыми словами."
    else:
        system_prompt = "Ты универсальный полезный ИИ-помощник. Отвечай вежливо и помогай во всех вопросах."

    history = await get_chat_history(id, system_prompt)

    history.append({
        "role": "user",
        "content": text
    })
    
    await save_message_to_db(id, text, "user")
    r = await ask_ai_with_history(history)
    if not r or str(r).strip() == "":
        r = "🤖 Извините, я не смог сформулировать ответ. Попробуйте еще раз."
        
    await save_message_to_db(id, r, "model")

    limit = 4000  # Безопасный размер одного сообщения
    if len(r) > limit:
        # Проходим циклом по строке с шагом в 4000 символов
        for i in range(0, len(r), limit):
            chunk = r[i:i + limit]
            await message.answer(chunk)
    else:
        # Если текст короткий, отправляем как обычно одним сообщением
        await message.answer(r)







async def main():
    # 1. Инициализируем пул подключений к PostgreSQL
    global db_pool, bot
    await init()
    
    # 2. Проверяем и создаем таблицы, если их нет
    await create()
    bot = Bot(token=TOKEN)
    print("🚀 Бот успешно запущен и готов к работе!")
    dp = Dispatcher()
    
    dp.include_router(router)
    try:
        # 3. Начинаем слушать сообщения от Telegram (Long Polling)
        await dp.start_polling(bot, drop_pending_updates=True)
    except KeyboardInterrupt:
        # Перехватываем Ctrl+C внутри асинхронного цикла
        print("\n⏳ Получен сигнал остановки. Завершаю работу...")
    finally:
        # 4. Корректно закрываем сессию бота при выключении
        print("🔌 Закрываю сессию бота...")
        await bot.session.close()
        
        # 5. Корректно закрываем пул базы данных, чтобы не висели коннекты
        if 'db_pool' in globals() and db_pool:
            print("🗄️ Закрываю пул подключений к PostgreSQL...")
            await db_pool.close()
            
        print("🛑 Бот успешно остановлен.")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
