import io
import csv
import time
import logging
import secrets
import hashlib
import hmac
import base64
import asyncio
from datetime import datetime, timedelta
from typing import Callable, Dict, Any, Awaitable

# Сетевые запросы для стартовой проверки админов
import aiohttp

# Ядро Aiogram 3.x
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    InlineKeyboardMarkup, 
    InlineKeyboardButton, 
    LabeledPrice, 
    PreCheckoutQuery,
    BufferedInputFile
)

# Переменные окружения и лимиты из твоего конфига
from config import (
    TOKEN, 
    SUPER_ADMIN_IDS, 
    PEPPER as pepper, 
    PROVIDER_TOKEN
)

# Импортируем готовые Middlewares и Фильтры безопасности из security.py
from security import (
    AuthMiddleware,
    ThrottlingMiddleware,
    brute_force,
    make_key_from_password,
    registration,
    entrance,
    notes_add,
    show_notes,
    notes_del,
    time_logout,
    run_export_csv,
    run_import_csv,
    row_process_password,
    reg_us_proc,
    reg_proc_pass,
    reg_proc_pass_salt,
    reg_proc_pass_time,
    rem_admin,
    prow_add_admin,
    prov_panel,
    panel,
    top_check,
    import_hand,
    buy_prem,
    check_prem_row,
    prem_admin,
    gen_key,
    tok_en
)

from database import (
    init, 
    create, 
    db_pool, 
    r, 
    check_redis, 
    add_redis, 
    del_redis, 
    get_db_id_by_tg,
    hand_is_ad
)











class AuthStates(StatesGroup):
    waiting_for_login = State()
    waiting_for_password = State()
    waiting_for_reg_username = State()
    waiting_for_reg_password = State()
    waiting_for_csv_file = State()
    token_wat = State()
    waiting_token_pass = State()
    waiting_notes = State()



async def is_admin(tg_id: int) -> bool:
    if tg_id in SUPER_ADMIN_IDS:
        return True
    
    db_id = await get_db_id_by_tg(tg_id)
    if not db_id:
        return False
    
    row = await hand_is_ad(db_id)
    return row is not None


bot = Bot(token=TOKEN)
dp = Dispatcher()



@dp.message(Command("start"))
async def handle_start(message: types.Message):
    us, db_id = await check_redis(message.from_user.id)
    is_auth = us is not None

    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[])
    
    if is_auth:
        keyboard.inline_keyboard.extend([
            [InlineKeyboardButton(text="📝 Заметки", callback_data="my_notes"),
             InlineKeyboardButton(text="➕ Добавить", callback_data="add_note")],
            [InlineKeyboardButton(text="📤 Экспорт CSV", callback_data="export_csv"),
             InlineKeyboardButton(text="📥 Импорт CSV", callback_data="import_csv")],
            [InlineKeyboardButton(text="🚪 Выйти", callback_data="logout")]
        ])
        
        if await is_admin(message.from_user.id):
            keyboard.inline_keyboard.append(
                [InlineKeyboardButton(text="👑 Админ-панель", callback_data="admin_panel")]
            )
    else:
        keyboard.inline_keyboard.extend([
            [InlineKeyboardButton(text="🔐 Войти", callback_data="login"),
             InlineKeyboardButton(text="📝 Регистрация", callback_data="register")]
        ])
    
    await message.answer(
        "👋 Добро пожаловать!\nВыберите действие:",
        reply_markup=keyboard
    )
    


@dp.message(Command("login"))
async def start_login(message: types.Message, state: FSMContext):
    us, db_id = await check_redis(message.from_user.id)
    is_auth = us is not None

    if us:
        await message.answer("❌ Вы уже авторизованы! Используйте /logout для выхода")
        return
    
    
    await message.delete()
    await state.set_state(AuthStates.waiting_for_login)
    await message.answer("🔐 Введите ваш логин:")


@dp.message(StateFilter(AuthStates.waiting_for_login), ~F.text.startswith("/"))
async def process_login(message: types.Message, state: FSMContext):
    us, _ = await check_redis(message.from_user.id)
    if us:
        await message.answer("❌ Вы уже авторизованы! Используйте /logout для выхода")
        await state.clear()
        return
    
    await state.update_data(username=message.text.strip())
    await state.set_state(AuthStates.waiting_for_password)
    await message.answer("🔑 Введите ваш пароль:")




@dp.message(StateFilter(AuthStates.waiting_for_password), ~F.text.startswith("/"))
async def process_password(message: types.Message, state: FSMContext):
    data = await state.get_data()
    username = data.get('username')
    password = message.text.strip()
    
    await message.delete()
    
    tg_id = message.from_user.id
    # Передаем tg_id третьим аргументом для проверки внутри entrance
    result, msg = await entrance(username, password, tg_id)
    
    if result:
        db_id, db_tg_id = result
        await state.clear()
        row = await row_process_password(db_id)
        hours = int(row)
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📱 Меню", callback_data="menu")]
        ])
        
        await message.answer(
            f"✅ Вы вошли в систему!\n"
            f"⏰ Автовыход через {hours} час(ов)\n\n"
            f"📝 /add_note - добавить заметку\n"
            f"📋 /check_notes - посмотреть заметки\n"
            f"📱 /start - открыть меню"
            )
        task = asyncio.create_task(_logout_task(message.from_user.id, message.chat.id))
        logout_tasks[message.from_user.id] = task

    else:
        await message.answer(msg)
        await state.clear()
        return







@dp.callback_query()
async def handle_callback(callback: types.CallbackQuery, state: FSMContext, db_id: int = None, us: str = None):
    await callback.answer()
    
    data = callback.data
    message = callback.message
    
    if data == "login":
        await state.set_state(AuthStates.waiting_for_login)
        await callback.message.edit_text("🔐 Введите ваш логин:")
        return
    elif data == "register":
        await state.set_state(AuthStates.waiting_for_reg_username)
        await callback.message.edit_text("🔐 Введите ваш логин:")
        return
    elif data == "menu":
        await handle_start(message)
        return

    if not us or not db_id:
        await message.answer("❌ Вы не авторизованы! Используйте /login")
        return

    if data == "my_notes":
        await message.answer(await show_notes(db_id, us))
        
    elif data == "logout":
        await close_session(callback.from_user.id)
        await message.answer("✅ Вы вышли из системы!")
            
    elif data == "add_note":
        await state.set_state(AuthStates.waiting_notes)
        await message.answer("📝 Отправьте вашу заметку или пароль обычным текстовым сообщением:")
        return

        
    elif data == "export_csv":
        await run_export_csv(db_id, us, message)
        
    elif data == "import_csv":
        await state.set_state(AuthStates.waiting_for_csv_file)
        await message.answer("📎 Пришлите CSV файл с вашими заметками:")
        
    elif data == "admin_panel":
        await admin_panel(message, callback.from_user.id)




@dp.message(Command("add_note") )
async def handle_add_note(message: types.Message, state: FSMContext, command: CommandObject):
    await state.set_state(AuthStates.waiting_notes)
    await message.answer("Отправьте свою заметку/пароль (только текст)")


@dp.message(StateFilter(AuthStates.waiting_notes), ~F.text.startswith("/"))
async def wat_notes(message: types.Message, state: FSMContext, db_id: int, us: str):
    if not message.text:
        await message.answer("⚠️ Пожалуйста, отправьте именно текстовое сообщение!")
        return

    result = await notes_add(db_id, message.text, us)
    await message.answer(result)
    
    await state.clear()




@dp.message(Command("check_notes") )
async def handle_checknotes(message: types.Message, db_id: int, us: str):
    result = await show_notes(db_id, us)
    await message.answer(result)




@dp.message(Command("del_notes"))
async def handle_del_note(message: types.Message, command: CommandObject, db_id: int):  
    if not command.args:
        await message.answer("⚠️ Введите в формате:\n`/del_notes номер_заметки`", parse_mode="Markdown")
        return
    
    row_args = command.args.strip()
    if not row_args.isdigit():
        await message.answer("❌ Номер заметки должен быть числом!")
        return
        
    note_id = int(row_args)
    res = await notes_del(db_id, note_id)
    
    if res:
        await message.answer(f"✅ Заметка {note_id} удалена!")
    else:
        await message.answer(f"❌ Не удалось удалить заметку {note_id}, возможно её нет или она не ваша")




@dp.message(Command("logout"))
async def handle_logout(message: types.Message):
    await close_session(message.from_user.id)
    await message.answer("✅ Вы вышли из системы!")



logout_tasks = {}


async def close_session(tg_id: int):
    await del_redis(tg_id)
    task = logout_tasks.pop(tg_id, None)
    if task and not task.done():
        task.cancel()

        

async def _logout_task(tg_id: int, chat_id: int):
    try:
        expire_at_str = await r.get(f"expire_at:{tg_id}")
        if not expire_at_str:
            return
            
        seconds_to_wait = int(expire_at_str) - int(time.time())
        
        if seconds_to_wait > 0:
            await asyncio.sleep(seconds_to_wait)
        
        # Проверяем сессию по tg_id
        us, db_id = await check_redis(tg_id)
        if us:
            await close_session(tg_id)
            try:
                await bot.send_message(
                    chat_id=int(chat_id), 
                    text="⏰ Сессия истекла. Вы автоматически вышли из системы. Войдите снова через /login"
                )
            except Exception as e:
                logging.error(f"ошибка отправки сообщения об автовыходе: {e}")
                
    except asyncio.CancelledError:
        logging.info(f"Таск автовыхода для TG ID {tg_id} отменен.")



@dp.message(Command("auto_ex") )
async def handle_time(message: types.Message, command: CommandObject, tg_id: int, us: str):
    if not command.args:
        await message.answer("Введите в формате /auto_ex 'время'")
        return
    
    time_arg = command.args.strip()
    if not time_arg.isdigit():
        await message.answer("❌ Ты че ввёл, бро? Нужна цифра! Например: `/auto_ex 15`")
        return
    if int(time_arg) > 720:
        await message.answer("Время не должно превышать 720 часов")
        return
        
    y = await time_logout(int(time_arg), tg_id, us)
    await message.answer(y)


@dp.message(Command("status"))
async def handle_status(message: types.Message):
    username = message.from_user.username or str(message.from_user.id)
    status = brute_force.get_status(message.from_user.id)
    
    if status['is_blocked']:
        minutes = status['block_time'] // 60
        seconds = status['block_time'] % 60
        response = f"⛔ Заблокирован на {minutes} мин {seconds} сек"
    else:
        response = f"🔓 Попыток: {status['attempts']}/{status['max_attempts']}\n"
        response += f"Осталось: {status['remaining_attempts']}"
    
    await message.answer(response)


@dp.message(Command("remove_admin"))
async def remove_admin(message: types.Message, command: CommandObject):
    user_id = message.from_user.id
    if user_id not in SUPER_ADMIN_IDS:
        await message.answer("❌ Только супер-админ может удалять админов!")
        return
        
    if not command.args:
        await message.answer("📝 Использование: /remove_admin [username]")
        return
        
    username = command.args.strip()
    
    status = await rem_admin(username)    
        
    if status != "DELETE 0":
        await message.answer(f"✅ {username} больше не администратор!")
    else:
        await message.answer(f"❌ {username} не был администратором.")


@dp.message(Command("add_admin"))
async def add_admin(message: types.Message, command: CommandObject):
    id_user = message.from_user.id
    if id_user not in SUPER_ADMIN_IDS:
        await message.answer("❌ Только супер-админ может добавлять админов!")
        return
    if not command.args:
        await message.answer("📝 /add_admin [username]")
        return
        
    username = command.args.strip()
    
    st, row = await prow_add_admin(username)
        
    await message.answer(f"✅ {username} теперь администратор!")
    if st:
        await bot.send_message(chat_id=int(row), text=f"Вам был выданы права администратора на логин: {username}")



async def admin_panel(message: types.Message, tg_id: int):
    if not await is_admin(tg_id) and tg_id not in SUPER_ADMIN_IDS:
        await message.answer("❌ У вас нет прав администратора!")
        return

    try:
        # Сбор общей статистики из PostgreSQL
        counts = await prov_panel()

        # 2. Получение активных ID из Redis (сохраняем как строки для id_tg)
        active_ids = []
        async for key in r.scan_iter("fernet:*"): 
            try:
                key_str = key if isinstance(key, str) else key.decode('utf-8')
                parts = key_str.split(":")
                if len(parts) > 1:
                    # Сохраняем как TEXT, чтобы совпало с типом id_tg в БД
                    active_ids.append(parts[1]) 
            except IndexError:
                continue

        active_users = len(active_ids)
        active_str = "нет"

        # 3. Сопоставление сессий Redis с юзернеймами из PostgreSQL
        if active_ids:
            db_ids = [int(x) for x in active_ids if x.isdigit()]
            if db_ids:
                rows = await panel(db_ids)
                active_list = []
                for row in rows:
                    if row['username']:
                        active_list.append(f"@{row['username']}")
                    else:
                        active_list.append(f"TG ID: {row['id_tg']}")

                    
                if active_list:
                    active_str = ", ".join(active_list)


        # 4. Формирование красивого вывода статистики
        response = f"""
📊 *Статистика бота*

👥 *Пользователи:*
• Всего: {counts['total_users']}
• Сегодня: {counts['new_users_today']}
• Онлайн: {active_users}
• Активные: {active_str}

📝 *Заметки:*
• Всего: {counts['total_notes']}
• Сегодня: {counts['notes_today']}

👑 *Админы:* {counts['admin_count']}

💾 *База данных:* PostgreSQL
⚡ *Версия:* 3.1 (Redis Only Auth)
"""
        await message.answer(response, parse_mode="Markdown")

    except Exception as e:
        # Отлов любых ошибок и вывод в понятном HTML-формате
        logging.error(f"Ошибка в админ-панели: {e}", exc_info=True)
        await message.answer(f"⚠️ Ошибка в коде админки:\n<code>{e}</code>", parse_mode="HTML")



@dp.message(Command("top"))
async def top_users(message: types.Message):
    id_user = message.from_user.id
    if not await is_admin(id_user) and id_user not in SUPER_ADMIN_IDS:
        await message.answer("❌ У вас нет прав администратора!")
        return
    
    top = await top_check()
        
    response = "🏆 **Топ пользователей:**\n\n"
    for i, row in enumerate(top, 1):
        medal = ["🥇", "🥈", "🥉"][i-1] if i <= 3 else f"{i}."
        response += f"{medal} @{row['username']} — {row['note_count']} заметок\n"
    
    total_users = len(top)
    total_notes = sum(row['note_count'] for row in top)
    avg_notes = total_notes / total_users if total_users > 0 else 0
    response += f"\n📊 Среднее: {avg_notes:.1f} заметок на пользователя"
    await message.answer(response, parse_mode="Markdown")




@dp.message(Command("myid"))
async def get_my_id(message: types.Message):
    await message.answer(
        f"🆔 Ваш Telegram ID: `{message.from_user.id}`",
        parse_mode="Markdown"
    )




@dp.message(Command("export_csv") )
async def export_notes_csv(message: types.Message, db_id: int, us: str):
    await run_export_csv(db_id, us, message)



@dp.message(Command("import_csv") )
async def import_notes_csv(message: types.Message, state: FSMContext, db_id: int):
    try:
        
        row = await import_hand(db_id)

        # Если запись в БД найдена
        if row:
            is_premium = row['is_premium']
            premium_until = row['premium_until']

            # 2. ПРОВЕРКА: Если флаг FALSE ИЛИ дата пустая ИЛИ дата уже в прошлом (меньше "сейчас")
            if not is_premium or not premium_until or premium_until < datetime.now():
                await message.answer("❌ Эта функция доступна только для Premium-пользователей!\nКупить премиум: /buy")
                return # Стопаем функцию, стейт не включится
        else:
            await message.answer("❌ Пользователь не найден в базе данных.")
            return

    except Exception as e:
        # Выводим реальную ошибку в консоль сервера, чтобы вы видели, если что-то сломается
        logging.error(f"Ошибка при проверке премиума: {e}")
        await message.answer("⚠️ Произошла ошибка при проверке вашего статуса.")
        return

    # Если всё хорошо и премиум активен — включаем ожидание файла
    await state.set_state(AuthStates.waiting_for_csv_file)
    await message.answer("📎 Пришлите CSV файл с вашими заметками:")




@dp.message(StateFilter(AuthStates.waiting_for_csv_file))
async def process_import_file(message: types.Message, state: FSMContext, db_id: int, us: str):
    if not message.document:
        await state.clear()
        await message.answer("⚠️ Это не файл! Пожалуйста, пришлите именно документ в формате CSV.")
        return
    
    if not us:
        await state.clear()
        await message.answer("❌ Сессия истекла или вы не авторизованы! Используйте /login")
        return

    # Запускаем ваш стандартный импорт
    await run_import_csv(db_id, us, message)
    # Сбрасываем состояние ожидания файла
    await state.clear()



@dp.message(Command("buy") )
async def send_payment_invoice(message: types.Message, db_id: int):
    payload_id = f"premium_{db_id}_{int(time.time())}"

    await message.bot.send_invoice(
        chat_id=message.chat.id,
        title="Месяц безлимитных заметок",
        description="Полный премиум-доступ в боте на 30 дней (безлимитные заметки и возможность делать импорт)",
        provider_token=PROVIDER_TOKEN,
        currency="RUB",
        prices=[
            LabeledPrice(label="Премиум подписка", amount=9900), # 99.00 RUB
        ],
        start_parameter="premium_pay",
        payload=payload_id,
        need_email=True, # ЮKassa требует для чеков по 54-ФЗ
        send_email_to_provider=True
    )



@dp.pre_checkout_query()
async def process_pre_checkout_query(pre_checkout_query: PreCheckoutQuery):
    await pre_checkout_query.answer(ok=True)





@dp.message(F.successful_payment)
async def successful_payment(message: types.Message):
    payment_info = message.successful_payment
    tg_id = message.from_user.id
    
    try:
        premium_until = datetime.now() + timedelta(days=30)
        
        await buy_prem(premium_until, tg_id)
        
        amount_rub = payment_info.total_amount // 100
        await message.answer(
            f"✅ **Оплата успешно принята!**\n"
            f"💰 Сумма: {amount_rub} руб.\n"
            f"👑 Премиум активирован для вашего Telegram-аккаунта до: {premium_until.strftime('%d.%m.%Y %H:%M')}"
        )
        logging.info(f"💳 Telegram ID {tg_id} успешно купил Премиум для всех своих логинов.")
        
    except Exception as e:
        logging.error(f"❌ Ошибка при начислении премиума: {e}")
        await message.answer("⚠️ Оплата прошла, но возникла ошибка при активации. Пожалуйста, напишите администратору!")




@dp.message(Command("prem_st") )
async def check_prem(message: types.Message, tg_id: int):
    row = await check_prem_row(tg_id)
    if row:
        premium_time = row['premium_until']
        if premium_time and premium_time > datetime.now():
            remaining = premium_time - datetime.now()
            days = remaining.days
            hours = remaining.seconds // 3600
            await message.answer(f"👑 На вашем аккаунте осталось дней: {days} и {hours} час(ов)")
            return
    await message.answer("ℹ️ У вас нет активного премиума. Купить: /buy")





@dp.message(Command("prem_for_admins"))
async def аааа(message: types.Message, command: CommandObject):
    if message.from_user.id not in SUPER_ADMIN_IDS:
        await message.answer("❌ Только супер-админ может добавлять админов!")
        return

    if not command.args:
        await message.answer("📝 Используйте: /prem_for_admins [id]")
        return
    
    tg_id = command.args.strip()
    
    if not tg_id.isdigit():
        await message.answer("❌ Ошибка! ID должен состоять только из цифр.")
        return
    
    try:
        premium_until = datetime.now() + timedelta(days=3000)
        
        # 3. Делаем запрос (tg_id уходит в базу как строка/текст)
        
        result = await prem_admin(premium_until, int(tg_id))    
        if result == "UPDATE 0":
            await message.answer(f"⚠️ Премиум НЕ выдан. Пользователь с ID {tg_id} не найден в базе.")
        else:
            await message.answer(f"✅ Премиум успешно выдан пользователю {tg_id} на 3000 дней!")
            try:
                await bot.send_message(
                    chat_id=int(tg_id), 
                    text="🎉 Ура! Администратор выдал вам премиум-доступ на 3000 дней!"
                    )
                    # Опционально: сообщаем админу, что пользователь уведомлен
                await message.answer(f"🔔 Пользователь {tg_id} успешно уведомлен об активации.")
            except Exception as user_err:
                    # Если пользователь заблокировал бота, Telegram выдаст ошибку, но бот не упадет
                logging.warning(f"Не удалось отправить сообщение пользователю {tg_id}: {user_err}")
                await message.answer(f"⚠️ Премиум выдан, но бот не смог написать пользователю (возможно, он заблокировал бота).")

    except Exception as e:
        logging.error(f"Ошибка при выдаче премиума: {e}", exc_info=True)
        await message.answer("❌ Произошла ошибка при работе с базой данных.")




@dp.message(Command("create_key"))
async def generate_access_key(message: types.Message):

    tg_id = message.from_user.id
    new_key = secrets.token_hex(8) 
    
    await gen_key(new_key, int(tg_id))
    await message.answer(
        f"🔑 Ваш токен для временного входа: <code>{new_key}</code>", 
        parse_mode="HTML"
    )



@dp.message(Command("token_in_akk"))
async def handle_token_login(message: types.Message, command: CommandObject, state: FSMContext):
    us, _ = await check_redis(message.from_user.id)
    if us:
        await message.answer("❌ Вы уже авторизованы! Используйте /logout для выхода")
        await state.clear()
        return
    
    await state.set_state(AuthStates.token_wat)
    await message.answer("Отправьте токен входа:")
    




@dp.message(StateFilter(AuthStates.token_wat))
async def fsm_token_entrance(message: types.Message, state: FSMContext):
    if not message.text:
        await state.clear()
        return
    await state.update_data(token=message.text)
    await state.set_state(AuthStates.waiting_token_pass)
    await message.answer("Отправьте пароль:")
    


    
@dp.message(StateFilter(AuthStates.waiting_token_pass))
async def fsm_token_pass(message: types.Message, state: FSMContext):
    current_tg_id = message.from_user.id
    data = await state.get_data()
    token = data.get('token')
    if not message.text:
        await state.clear()
        return

    db_id, status = await token_entrance(token, current_tg_id, message.text)
    if db_id:
        await state.clear()
        await message.answer(
            f"🚀 Вход по токену выполнен успешно!\n"
            f"⏰ Ваша временная сессия закроется автоматически через 1 час.\n\n"
            f"📱 Откройте меню: /start"
        )
        task = asyncio.create_task(_logout_task(current_tg_id, message.chat.id))
        logout_tasks[current_tg_id] = task
    else:
        await message.answer(status)



async def token_entrance(token: str, current_tg_id: int, password: str):
    allowed, message = brute_force.check_attempt(current_tg_id)
    if not allowed:
        return None, message

    us, _ = await check_redis(current_tg_id)
    if us:
        return None, "❌ Вы уже авторизованы в системе! Сначала выйдите через /logout"

    
    user_row = await tok_en(token)
    if user_row is not None:
        db_id = int(user_row['id'])
        db_salt = user_row['password_salt']
        db_pass = user_row['password_hash']
        
        input_pass = password + db_salt + pepper
        current_hash = hashlib.sha256(input_pass.encode()).hexdigest()
                
        if hmac.compare_digest(current_hash, db_pass):
            brute_force.record_attempt(current_tg_id, True)
            
            await close_session(current_tg_id)

            loop = asyncio.get_running_loop()
            user_key_bytes = await loop.run_in_executor(
                None, make_key_from_password, password, db_salt, pepper
            )
            user_key = user_key_bytes.decode('utf-8')

            await add_redis(current_tg_id, db_id, user_key, hours=1)
            logging.info(f"✅ Тестер {current_tg_id} вошел по токену в DB ID: {db_id}")
            return db_id, "OK"

    brute_force.record_attempt(current_tg_id, False)
    return None, "❌ Неверный или просроченный токен доступа!"



async def hhh(session, chat_id):
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    payload = {"chat_id": chat_id, "text": "Бот запустился! 🚀"}

    try:
        async with session.post(url, json=payload) as res:
            if res.status == 200:
                logging.info(f"Сообщение успешно отправлено админу {chat_id}")
            else:
                err_text = await res.text()
                logging.error(f"Error, сообщение не доставлено для {chat_id}. Статус: {res.status}, Ответ: {err_text}")
    except Exception as e:
        logging.error(f"Ошибка при отправке админу {chat_id}: {e}")




async def cons():
    async with aiohttp.ClientSession() as session:
        f = [hhh(session, id) for id in SUPER_ADMIN_IDS]
        await asyncio.gather(*f)









@dp.message(Command("reg"))
async def start_reg(message: types.Message, state: FSMContext):
    
    us, db_id = await check_redis(message.from_user.id)
    is_auth = us is not None

    
    if us:
        await message.answer("❌ Вы уже авторизованы! Используйте /logout для выхода")
        return
    
    await state.set_state(AuthStates.waiting_for_reg_username)
    await message.answer(
        "📝 Придумайте логин:\n"
        "• От 3 до 20 символов\n"
        "• Только буквы, цифры и _"
    )





@dp.message(StateFilter(AuthStates.waiting_for_reg_username), ~F.text.startswith("/"))
async def process_reg_username(message: types.Message, state: FSMContext):
    # ИСПРАВЛЕНО: Проверяем строго по Telegram ID!
    us, _ = await check_redis(message.from_user.id)
    if us:
        await message.answer("❌ Вы уже авторизованы! Используйте /logout для выхода")
        await state.clear()
        return
        
    username = message.text.strip()
    if len(username) < 3 or len(username) > 20:
        await message.answer("❌ Логин должен быть от 3 до 20 символов!")
        return
    if not username.replace('_', '').isalnum():
        await message.answer("❌ Логин может содержать только буквы, цифры и _")
        return
    
    exists = await reg_us_proc(username)
    if exists:
        await message.answer("❌ Этот логин уже занят! Придумайте другой.")
        return
    
    await state.update_data(username=username)
    await state.set_state(AuthStates.waiting_for_reg_password)
    await message.answer(
        f"✅ Логин `{username}` свободен!\n\n"
        f"🔑 Теперь придумайте пароль:\n"
        f"• Минимум 6 символов\n"
        f"• Содержит хотя бы одну цифру\n"
        f"• Максимум 64 символа",
        parse_mode="Markdown"
    )




@dp.message(StateFilter(AuthStates.waiting_for_reg_password), ~F.text.startswith("/"))
async def process_reg_password(message: types.Message, state: FSMContext):
    data = await state.get_data()
    username = data.get('username')
    password = message.text.strip()
    
    if len(password) < 6:
        await message.answer("❌ Пароль должен быть минимум 6 символов!")
        return
    if len(password) > 64:
        await message.answer("❌ Пароль слишком длинный (макс. 64 символа)")
        return
    if not any(c.isdigit() for c in password):
        await message.answer("❌ Пароль должен содержать хотя бы одну цифру!")
        return
    
    tg_id = message.from_user.id
    result = await registration(username, password, tg_id)
    
    if "✅" in result:
        raw_id = await reg_proc_pass(username)
            
        if raw_id:
            db_id = int(raw_id)
            salt = await reg_proc_pass_salt(db_id)
                
            if salt:
                await close_session(tg_id)
                    
                loop = asyncio.get_running_loop()
                user_key_bytes = await loop.run_in_executor(
                    None, 
                    make_key_from_password, 
                    password, 
                    salt, 
                    pepper
                )
                user_key = user_key_bytes.decode('utf-8')
                    
                db_time = await reg_proc_pass_time(db_id)
                session_hours = int(db_time) if db_time else 1
                await add_redis(tg_id, db_id, user_key, hours=session_hours)

                    
                task = asyncio.create_task(_logout_task(message.from_user.id, message.chat.id))
                logout_tasks[message.from_user.id] = task
                    
                logging.info(f"✅ Пользователь {username} (DB ID: {db_id}, TG ID: {tg_id}) успешно вошел при регистрации")
                    
        await state.clear()
        await message.answer(
            f"{result}\n\n"
            f"✅ Вы автоматически вошли в систему!\n"
            f"⏰ Автовыход через 1 час\n\n"
            f"📝 /add_note - добавить заметку\n"
            f"📋 /check_notes - посмотреть заметки\n"
            f"📱 /start - открыть меню"
        )
    else:
        await message.answer(result)










