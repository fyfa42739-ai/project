import base64
import hashlib
import hmac
import io
import csv
import logging
import secrets
import time
import asyncio
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware, types
from aiogram.filters import BaseFilter, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, TelegramObject


# Криптография Fernet и PBKDF2
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

# Импорт перца и токена оплаты из конфига
from config import PEPPER as pepper
from config import PROVIDER_TOKEN

# Импортируем ВСЕ функции нижнего уровня, которые вы объявили в database.py
from database import (
    add_admin_k,
    add_redis,
    avto,
    check_redis,
    db_buy_prem,
    db_check_prem,
    db_gen_key,
    db_import_check,
    db_panel,
    db_prem_admin,
    db_prov_panel,
    db_tok_en,
    db_top,
    del_not,
    del_redis,
    hand_add,
    hand_add_else,
    hand_add_not,
    hand_addd_not,
    hand_ent,
    hand_export,
    hand_import,
    hand_is_ad,
    hand_notes_count,
    hand_pr_reg,
    hand_proc_reg,
    hand_reg,
    hand_reg_s,
    hand_reg_user,
    hand_rem_adm,
    hand_time_reg_proc,
    hand_unlock_time_row,
    reg_user_proc_hand,
    row_proc_log,
    show_not,
    stat_rem_ad,
    st_add,
    st_add_adm,
    r
)

# Настройка логирования
logging.basicConfig(level=logging.INFO)


class AuthMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any]
    ) -> Any:
        
        if isinstance(event, (Message, types.CallbackQuery)):
            tg_id = event.from_user.id
            
            us, db_id = await check_redis(tg_id)
            
            if db_id and us:
                data["tg_id"] = tg_id 
                data["db_id"] = db_id
                data["us"] = us

            if isinstance(event, Message):
                protected_commands = [
                    "/add_note", "/check_notes", "/del_notes", 
                    "/export_csv", "/import_csv", "/logout", "/buy", "/prem_st", "/auto_ex"
                ]
                if event.text and any(cmd in event.text for cmd in protected_commands):
                    if not us or not db_id:
                        await event.answer("❌ Вы не авторизованы! Используйте /login или /reg")
                        return

        return await handler(event, data)




class ThrottlingMiddleware(BaseMiddleware):
    def __init__(self, limit: int = 1):
        self.limit = limit
        super().__init__()

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any]
    ) -> Any:
        
        if isinstance(event, (Message, types.CallbackQuery)):
            user_id = event.from_user.id
            redis_key = f"throttle:{user_id}"
            
            is_throttled = await r.get(redis_key)
            
            if is_throttled:
                await event.answer("⏳ Не флуди! Пожалуйста, подожди немного.")
                return
            
            await r.set(redis_key, "1", ex=self.limit)
            
        return await handler(event, data)






class BruteForceProtection:
    def __init__(self):
        self.attempts = defaultdict(list)
        self.blocked = {}
        self.MAX_ATTEMPTS = 5  
        self.WINDOW_SECONDS = 300  
        self.BLOCK_SECONDS = 900   
        
    def check_attempt(self, tg_id: int) -> tuple[bool, str]:
        current_time = time.time()
        
        if tg_id in self.blocked:
            block_until, reason = self.blocked[tg_id]
            if current_time < block_until:
                remaining = int(block_until - current_time)
                minutes = remaining // 60
                seconds = remaining % 60
                return False, f"⛔ Доступ заблокирован на {minutes} мин {seconds} сек. Причина: {reason}"
            else:
                del self.blocked[tg_id]
                self.attempts[tg_id] = []
        
        self.attempts[tg_id] = [
            t for t in self.attempts[tg_id] 
            if current_time - t < self.WINDOW_SECONDS
        ]
        
        if len(self.attempts[tg_id]) >= self.MAX_ATTEMPTS:
            if tg_id not in self.blocked:
                block_until = current_time + self.BLOCK_SECONDS
                self.blocked[tg_id] = (block_until, "Слишком many неудачных попыток")
            
            remaining = int(self.BLOCK_SECONDS)
            minutes = remaining // 60
            seconds = remaining % 60
            return False, f"⛔ Слишком много попыток! Блокировка на {minutes} мин {seconds} сек"
        
        return True, "OK"
    
    def record_attempt(self, tg_id: int, success: bool):
        current_time = time.time()
        
        if not success:
            self.attempts[tg_id].append(current_time)
            logging.warning(f"Неудачная попытка входа для Telegram ID: {tg_id}")
            
            if len(self.attempts[tg_id]) >= self.MAX_ATTEMPTS:
                block_until = current_time + self.BLOCK_SECONDS
                self.blocked[tg_id] = (block_until, "Слишком много неудачных попыток")
                logging.error(f"Telegram ID {tg_id} заблокирован на {self.BLOCK_SECONDS} сек")
        else:
            self.attempts[tg_id] = []
            if tg_id in self.blocked:
                del self.blocked[tg_id]
            logging.info(f"Успешный вход для Telegram ID: {tg_id}")
    
    def get_status(self, tg_id: int) -> dict:
        current_time = time.time()
        recent_attempts = [
            t for t in self.attempts[tg_id]
            if current_time - t < self.WINDOW_SECONDS
        ]
        is_blocked = tg_id in self.blocked
        block_time = None
        if is_blocked:
            block_until, _ = self.blocked[tg_id]
            if current_time < block_until:
                block_time = int(block_until - current_time)
            else:
                del self.blocked[tg_id]
                is_blocked = False
        
        return {
            'attempts': len(recent_attempts),
            'max_attempts': self.MAX_ATTEMPTS,
            'is_blocked': is_blocked,
            'block_time': block_time,
            'remaining_attempts': max(0, self.MAX_ATTEMPTS - len(recent_attempts))
        }


brute_force = BruteForceProtection()


def make_key_from_password(password: str, salt: str, pepper: str) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=(salt + pepper).encode('utf-8'),
        iterations=100000,
    )
    return base64.urlsafe_b64encode(kdf.derive(password.encode('utf-8')))





async def close_session_fallback(tg_id: int):
    """ИСПРАВЛЕНО: Фоллбэк для удаления сессии без зацикливания файлов"""
    await del_redis(tg_id)


async def entrance(name: str, password: str, tg_id: int):
    allowed, message = brute_force.check_attempt(tg_id)
    if not allowed:
        return None, message
        
    user_row = await hand_ent(name)
    
    if user_row is not None:
        db_id = int(user_row['id'])
        db_pass = user_row['password_hash']
        db_salt = user_row['password_salt']
        db_id_tg = int(user_row['id_tg'])
        db_time = int(user_row['time'])
        
        us, _ = await check_redis(tg_id)
        if us:
            return None, "❌ Вы уже авторизованы! Используйте /logout для выхода"
            
        if db_id_tg != tg_id:
            brute_force.record_attempt(tg_id, False)
            return None, "Такого аккаунта не существует"
            
        input_pass = password + db_salt + pepper
        current_hash = hashlib.sha256(input_pass.encode()).hexdigest()
        
        if hmac.compare_digest(current_hash, db_pass):
            brute_force.record_attempt(tg_id, True)
            
            # ИСПРАВЛЕНО: вызов локальной функции-предохранителя сессий
            await close_session_fallback(tg_id)
                    
            loop = asyncio.get_running_loop()
            user_key_bytes = await loop.run_in_executor(
                None, make_key_from_password, password, db_salt, pepper
            )
            user_key = user_key_bytes.decode('utf-8')

            await add_redis(tg_id, db_id, user_key, hours=db_time)
            
            logging.info(f"✅ Пользователь {name} (ID: {db_id}) вошел в систему")
            return (db_id, db_id_tg), "OK"
    
    brute_force.record_attempt(tg_id, False)
    return None, "❌ Неверный логин или пароль!"


async def notes_add(user_id: int, text: str, us: str):
    f = Fernet(us.encode())
    
    # 1. Запрашиваем данные из базы. hand_add_not возвращает кортеж (tg_id, user_status)
    tg_id, user_status = await hand_add_not(user_id)
        
    is_premium = False
    if user_status:
        # user_status — это Record из базы, достаем значения по ключам
        if user_status['is_premium']:
            if user_status['premium_until'] and user_status['premium_until'] > datetime.now():
                is_premium = True
            else:
                # Если срок премиума истек, отключаем его в базе
                await hand_add_else(tg_id)

    # 2. Если премиума нет, проверяем лимит заметок за последние 7 дней
    if not is_premium:
        seven_days_ago = datetime.now() - timedelta(days=7)
        # ИСПРАВЛЕНО: передаем обязательные аргументы в функцию базы
        notes_count = await hand_notes_count(user_id, seven_days_ago)
            
        if notes_count >= 10:
            return (
                "❌ Достигнут лимит бесплатных заметок!\n"
                "Вы можете создавать не более 10 заметок в неделю.\n"
                "👑 Купите премиум с помощью команды /buy, чтобы убрать ограничения!"
            )

    # 3. Проверяем локальный флуд-контроль (раз в минуту)
    unlock_time_row = await hand_unlock_time_row(user_id)
    
    if unlock_time_row:
        remaining = (unlock_time_row - datetime.now()).seconds
        if remaining > 0:
            return f"⏳ Подожди {remaining} сек"
        
    if len(text) > 4000:
        return "❌ Текст слишком длинный (макс. 4000 символов)"
        
    if not text or not text.strip():
        return "❌ Текст не может быть пустым!"
        
    # Шифруем текст заметки
    encrypted_text = f.encrypt(text.encode()).decode()
        
    # Вставляем заметку в базу
    await hand_addd_not(user_id, encrypted_text)
        
    # Обновляем блокировку на минуту вперед
    new_unlock = datetime.now() + timedelta(seconds=60)
    await hand_add(user_id, new_unlock)
    
    return "✅ Заметка добавлена! Следующая через минуту"


async def show_notes(user_id: int, us: str) -> str:
    f = Fernet(us.encode())
    
    # Запрашиваем список всех заметок из базы данных
    all_notes = await show_not(user_id)
    if not all_notes: 
        return "📝 У вас пока нет заметок."
    
    result = "📋 Ваши заметки:\n"
    for row in all_notes:
        try:
            # row['text'] — это зашифрованная строка из PostgreSQL
            encrypted_bytes = row['text'].encode()
            decrypted_text = f.decrypt(encrypted_bytes).decode()
            result += f"• ID: {row['id']} | text: {decrypted_text}\n"
        except Exception:
            result += f"• ID: {row['id']} | ❌ Ошибка расшифровки\n"
    
    return result


async def notes_del(tg_id: int, note_id: int):
    """Удаляет заметку пользователя, предварительно проверив его авторизацию"""
    us, _ = await check_redis(tg_id)
    if not us:
        return False

    # Внутренний ID пользователя мы получаем из Middleware, 
    # но для надежности запроса del_not принимает note_id и db_id пользователя.
    # Чтобы не путать аргументы, хендлер передает сюда db_id как id_user.
    status = await del_not(note_id, tg_id)
    return status != "DELETE 0"


async def time_logout(time_val: int, tg_id: int, us: str):
    """Обновляет время жизни сессии пользователя в базе данных"""
    if not us:
        return "❌ Вы не авторизованы!"
    await avto(time_val, tg_id)
    return f"✅ Время автовыхода установлено на {time_val} час(ов)"


async def run_export_csv(db_id: int, us: str, message: types.Message):
    """Экспортирует все заметки пользователя в зашифрованный CSV файл"""
    f = Fernet(us.encode())
    notes = await hand_export(db_id)
    if not notes:
        await message.answer("📝 У вас пока нет заметок для экспорта!")
        return
    
    output = io.StringIO()
    writer = csv.writer(output, delimiter=';')
    writer.writerow(['ID', 'Текст', 'Дата создания'])
    
    for row in notes:
        try:
            decrypted = f.decrypt(row['text'].encode()).decode()
            writer.writerow([row['id'], decrypted, row['created_at']])
        except Exception:
            writer.writerow([row['id'], '❌ Ошибка расшифровки', row['created_at']])
    
    output.seek(0)
    file_data = output.getvalue()
    
    await message.answer_document(
        document=types.BufferedInputFile(
            file_data.encode('utf-8-sig'),
            filename=f'notes_{db_id}_{datetime.now().strftime("%Y-%m-%d")}.csv'
        ),
        caption=f"📊 Экспорт заметок ({len(notes)} шт.)"
    )


async def run_import_csv(db_id: int, us: str, message: types.Message):
    """Импортирует и шифрует заметки из присланного CSV файла"""
    max_size = 10 * 1024 * 1024
    if message.document.file_size > max_size:
        await message.answer("Файл не должен превышать 10 мб")
        return
    if not message.document:
        await message.answer("📎 Пришлите CSV файл с заметками!")
        return
    if not message.document.file_name.endswith('.csv'):
        await message.answer("❌ Нужен файл в формате CSV!")
        return
    try:
        file = await message.bot.get_file(message.document.file_id)
        file_content = await message.bot.download_file(file.file_path)
    except Exception as e:
        await message.answer(f"❌ Ошибка скачивания файла: {e}")
        return
        
    try:
        text = file_content.read().decode('utf-8-sig')
        reader = csv.DictReader(io.StringIO(text), delimiter=';')
    except Exception as e:
        await message.answer(f"❌ Ошибка чтения CSV: {e}")
        return
               
    f_cipher = Fernet(us.encode())
    for row in reader:
        note_text = row.get('Текст') or row.get('text')
        if note_text:
            note_text = note_text.strip()
            if note_text and note_text != 'Текст' and note_text != 'text':
                try:
                    encrypted = f_cipher.encrypt(note_text.encode()).decode('utf-8')
                    await hand_import(db_id, encrypted)
                except Exception:
                    continue
                
    await message.answer("✅ Импорт завершен!")


async def row_process_password(db_id):
    return await row_proc_log(db_id)




async def rem_admin(username):
    target_user_id = await hand_rem_adm(username)
    if not target_user_id:
        return f"❌ Пользователь {username} не найден!"
    status = await stat_rem_ad(target_user_id)
    return status
        

async def prow_add_admin(username):
    user_id = await st_add_adm(username)
    if not user_id:
        return False, f"❌ Пользователь {username} не найден!"

    admin_exists = await st_add(user_id)
    if admin_exists:
        return False, f"⚠️ {username} уже админ!"
        
    return True, await add_admin_k(user_id, username)
    

async def prov_panel():
    return await db_panel()


async def panel(db_ids):
    return await db_prov_panel(db_ids)


async def top_check():
    top = await db_top()
    if not top:
        return []
    return top
        

async def import_hand(db_id):
    return await db_import_check(db_id)


async def buy_prem(premium_until, tg_id):
    await db_buy_prem(premium_until, int(tg_id))


async def check_prem_row(tg_id):
    return await db_check_prem(tg_id)


async def prem_admin(premium_until, tg_id):
    await db_prem_admin(premium_until, int(tg_id))


async def gen_key(new_key, tg_id):
    await db_gen_key(new_key, tg_id)


async def tok_en(token):
    return await db_tok_en(token)




async def registration(name: str, password: str, id_tg: int):
    if len(password) < 6:
        return "❌ Пароль должен быть минимум 6 символов!"
    
    if len(password) > 64:
        return "❌ Пароль слишком длинный (макс. 64 символа)"
    
    if not any(c.isdigit() for c in password):
        return "❌ Пароль должен содержать хотя бы одну цифру!"
    
    count = await hand_pr_reg(id_tg)
    if count >= 3:
        return "❌ Вы превысили лимит аккаунтов (3)"
    
    salt = secrets.token_hex(32)
    fin_pass = password + salt + pepper
    hesh_pass = hashlib.sha256(fin_pass.encode()).hexdigest()
    time_val = 1
    
        # Оборачиваем в транзакцию, чтобы если упадет создание заметки, юзер не создался «сломанным»
    user_id = await hand_proc_reg(name, hesh_pass, salt, id_tg, time_val)

            # Генерируем ключ шифрования
    loop = asyncio.get_running_loop()
    user_key_bytes = await loop.run_in_executor(
        None, 
        make_key_from_password, 
        password, 
        salt, 
        pepper
        )
    user_key = user_key_bytes.decode('utf-8')

    cipher = Fernet(user_key)
    encrypted_note = cipher.encrypt("Моя первая заметка".encode()).decode('utf-8')
            
    await hand_reg(user_id, encrypted_note)
            
    return "✅ Успешная регистрация!"


async def reg_us_proc(username):
    return await hand_reg_s(username)

async def reg_proc_pass(username):
    return await hand_reg_user(username)

async def reg_proc_pass_salt(db_id):
    return await hand_time_reg_proc(db_id)

async def reg_proc_pass_time(db_id):
    return await reg_user_proc_hand(db_id)