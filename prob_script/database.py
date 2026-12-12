import logging
import asyncio
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler

# СУБД драйверы
import asyncpg
import redis.asyncio as aioredis

# Переменные окружения из вашего конфига
from config import (
    PG_USER as user,
    PG_PASSWORD as password,
    PG_DATABASE as database,
    PG_HOST as host,
    PG_PORT as port,
    SUPER_ADMIN_IDS,
    TOKEN
)

# Переменные пула и клиента Redis, которые используются внутри файла
db_pool = None
r = aioredis.Redis(host="localhost", port=6379, db=0, decode_responses=True)

# Инициализируем логирование
logging.basicConfig(level=logging.INFO)


async def init():
    """ИСПРАВЛЕНО: Возвращена функция инициализации пула, без неё бот не запустится!"""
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


async def create():
    async with db_pool.acquire() as conn:
        # 1. Сначала создаем базовые таблицы (если их не было)
        await conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id SERIAL PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            password_salt TEXT NOT NULL,
            id_tg BIGINT NOT NULL,
            time INTEGER NOT NULL DEFAULT 1,
            is_premium BOOLEAN DEFAULT FALSE, 
            premium_until TIMESTAMP,
            access_token TEXT DEFAULT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        
        await conn.execute("""
        CREATE TABLE IF NOT EXISTS notes (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id), 
            text TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)

        await conn.execute("""
        CREATE TABLE IF NOT EXISTS admins (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE
        );
        """)
    
        await conn.execute("""
        CREATE TABLE IF NOT EXISTS note_locks (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            unlock_time TIMESTAMP NOT NULL
        );
        """)
            
    print("🗄️ Таблицы PostgreSQL проверены, миграции применены!")



async def add_redis(tg_id: int, db_id: int, fernet: str, hours: int = 1) -> bool:
    try:
        ttl = hours * 3600
        expire_at = int(time.time()) + ttl
        
        await r.set(f"fernet:{tg_id}", fernet, ex=ttl)
        await r.set(f"session_db_id:{tg_id}", str(db_id), ex=ttl)
        await r.set(f"expire_at:{tg_id}", expire_at, ex=ttl)
        return True
    except aioredis.ConnectionError:
        logging.error("Бля, Редис упал и не отвечает в add_redis!")
        return False


async def check_redis(tg_id: int):
    try:
        fernet = await r.get(f"fernet:{tg_id}")
        db_id_str = await r.get(f"session_db_id:{tg_id}")
        
        if fernet and db_id_str:
            return fernet, int(db_id_str)
        return None, None
    except aioredis.ConnectionError:
        logging.error("Бля, Редис упал в check_redis!")
        return None, None


async def del_redis(tg_id: int) -> bool:
    try:
        res1 = await r.delete(f"fernet:{tg_id}")
        res2 = await r.delete(f"session_db_id:{tg_id}")
        await r.delete(f"expire_at:{tg_id}")
        return bool(res1 or res2)
    except aioredis.ConnectionError:
        logging.error("Бля, Редис упал в del_redis!")
        return False


async def get_db_id_by_tg(tg_id: int) -> int:
    async with db_pool.acquire() as conn:
        return await conn.fetchval("SELECT id FROM users WHERE id_tg = $1", tg_id)


async def hand_is_ad(db_id: int):
    async with db_pool.acquire() as conn:
        return await conn.fetchrow("SELECT id FROM admins WHERE user_id = $1", db_id)




async def hand_ent(name: str):
    async with db_pool.acquire() as conn:
        return await conn.fetchrow("SELECT id, password_hash, password_salt, id_tg, time FROM users WHERE username = $1", name)


async def hand_add_not(user_id: int):
    async with db_pool.acquire() as conn:
        tg_id = await conn.fetchval("SELECT id_tg FROM users WHERE id = $1", user_id)
        user_status = await conn.fetchrow("SELECT is_premium, premium_until FROM users WHERE id_tg = $1 LIMIT 1", tg_id)
    return tg_id, user_status


async def hand_add_else(tg_id):
    async with db_pool.acquire() as conn:
        return await conn.execute("UPDATE users SET is_premium = FALSE WHERE id_tg = $1", tg_id)


async def hand_notes_count(user_id, seven_days_ago):
    """ИСПРАВЛЕНО: Переменные user_id и seven_days_ago теперь принимаются аргументами"""
    async with db_pool.acquire() as conn:
        return await conn.fetchval("SELECT COUNT(*) FROM notes WHERE user_id = $1 AND created_at >= $2", user_id, seven_days_ago)


async def hand_unlock_time_row(user_id):
    async with db_pool.acquire() as conn:
        return await conn.fetchval("SELECT unlock_time FROM note_locks WHERE user_id = $1 AND unlock_time > CURRENT_TIMESTAMP", user_id)


async def hand_addd_not(user_id, encrypted_text):
    async with db_pool.acquire() as conn:
        return await conn.execute("INSERT INTO notes (user_id, text) VALUES ($1, $2)", user_id, encrypted_text)


async def hand_add(user_id, new_unlock):
    async with db_pool.acquire() as conn:
        return await conn.execute(
            """INSERT INTO note_locks (user_id, unlock_time) VALUES ($1, $2)
            ON CONFLICT (user_id) DO UPDATE SET unlock_time = EXCLUDED.unlock_time""", user_id, new_unlock
        )


async def show_not(user_id):
    async with db_pool.acquire() as conn:
        return await conn.fetch("SELECT id, text FROM notes WHERE user_id = $1", user_id)


async def del_not(note_id, id_user):
    async with db_pool.acquire() as conn:
        return await conn.execute("DELETE FROM notes WHERE id = $1 AND user_id = $2", note_id, id_user)


async def avto(time_val, tg_id):
    async with db_pool.acquire() as conn:
        return await conn.execute("UPDATE users SET time = $1 WHERE id_tg = $2", time_val, tg_id)


async def hand_export(db_id):
    async with db_pool.acquire() as conn:
        return await conn.fetch("SELECT id, text, created_at FROM notes WHERE user_id = $1", db_id)


async def hand_import(db_id, encrypted_text):
    """ИСПРАВЛЕНО: Из базы убран весь код парсинга CSV-файла (он должен быть в security/handlers). 
    Здесь оставлен только чистый SQL-запрос на добавление записи."""
    async with db_pool.acquire() as conn:
        await conn.execute("INSERT INTO notes (user_id, text) VALUES ($1, $2)", db_id, encrypted_text)
        return True


async def row_proc_log(db_id):
    async with db_pool.acquire() as conn:
        return await conn.fetchval("SELECT time FROM users WHERE id = $1", db_id)




async def hand_rem_adm(username):
    async with db_pool.acquire() as conn:
        return await conn.fetchval("SELECT id FROM users WHERE username = $1", username)


async def stat_rem_ad(target_user_id):
    async with db_pool.acquire() as conn:
        return await conn.execute("DELETE FROM admins WHERE user_id = $1", target_user_id)


async def st_add_adm(username):
    async with db_pool.acquire() as conn:
        return await conn.fetchval("SELECT id FROM users WHERE username = $1", username)


async def st_add(user_id):
    async with db_pool.acquire() as conn:
        return await conn.fetchval("SELECT id FROM admins WHERE user_id = $1", user_id)


async def add_admin_k(user_id, username):
    async with db_pool.acquire() as conn:
        await conn.execute("INSERT INTO admins (user_id) VALUES ($1)", user_id)
        return await conn.fetchval("SELECT id_tg FROM users WHERE username = $1", username)


async def db_panel():
    """Собирает общую статистику для админ-панели бота"""
    async with db_pool.acquire() as conn:
        return await conn.fetchrow("""
        SELECT 
            (SELECT COUNT(*) FROM users) as total_users,
            (SELECT COUNT(*) FROM notes) as total_notes,
            (SELECT COUNT(*) FROM notes WHERE created_at::date = CURRENT_DATE) as notes_today,
            (SELECT COUNT(*) FROM admins) as admin_count,
            (SELECT COUNT(*) FROM users WHERE created_at::date = CURRENT_DATE) as new_users_today
        """)


async def db_prov_panel(db_ids):
    """Получает id_tg и username для активных сессий (онлайн пользователей)"""
    async with db_pool.acquire() as conn:
        return await conn.fetch(
            "SELECT id_tg, username FROM users WHERE id_tg = ANY($1::bigint[])", 
            db_ids
        )


async def db_top():
    """Выводит ТОП-10 пользователей по количеству созданных заметок"""
    async with db_pool.acquire() as conn:
        return await conn.fetch("""
        SELECT u.username, COUNT(n.id) as note_count
        FROM users u
        LEFT JOIN notes n ON u.id = n.user_id
        GROUP BY u.id, u.username
        ORDER BY note_count DESC
        LIMIT 10
        """)


async def db_import_check(db_id):
    """Проверяет премиум-статус пользователя перед началом импорта"""
    async with db_pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT is_premium, premium_until FROM users WHERE id = $1", 
            db_id
        )


async def db_buy_prem(premium_until, tg_id):
    """Активирует премиум при успешной оплате через платежную систему"""
    async with db_pool.acquire() as conn:
        return await conn.execute(
            """UPDATE users 
            SET is_premium = TRUE, premium_until = $1 
            WHERE id_tg = $2""",
            premium_until, tg_id
        )


async def db_check_prem(tg_id):
    """Получает дату окончания премиума по Telegram ID"""
    async with db_pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT premium_until FROM users WHERE id_tg = $1", 
            tg_id
        )


async def db_prem_admin(premium_until, tg_id):
    """ИСПРАВЛЕНО: Принудительная выдача премиума администратором (исправлен синтаксис int(tg_id))"""
    async with db_pool.acquire() as conn:
        return await conn.execute(
            """UPDATE users 
            SET is_premium = TRUE, premium_until = $1 
            WHERE id_tg = $2""",
            premium_until, int(tg_id)
        )


async def db_gen_key(new_key, tg_id):
    """Сохраняет сгенерированный временный access-токен входа в базу"""
    async with db_pool.acquire() as conn:
        return await conn.execute(
            "UPDATE users SET access_token = $1 WHERE id_tg = $2", 
            str(new_key), int(tg_id)
            )


async def db_tok_en(token):
    """Ищет данные пользователя по присланному токену доступа"""
    async with db_pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT id, password_hash, password_salt, id_tg FROM users WHERE access_token = $1", 
            token.strip()
        )


async def hand_pr_reg(id_tg):
    async with db_pool.acquire() as conn:
        return await conn.fetchval("SELECT COUNT(*) FROM users WHERE id_tg = $1", id_tg)



async def hand_proc_reg(name, hesh_pass, salt, id_tg, time_val):
    async with db_pool.acquire() as conn:
        async with conn.transaction():
            return await conn.fetchval(
                """INSERT INTO users (username, password_hash, password_salt, id_tg, time) 
                VALUES ($1, $2, $3, $4, $5) RETURNING id""",
                name, hesh_pass, salt, id_tg, time_val
                )


async def hand_reg(user_id, encrypted_note):
    async with db_pool.acquire() as conn:
        return await conn.execute(
            "INSERT INTO notes (user_id, text) VALUES ($1, $2)", 
            user_id, encrypted_note
            )

async def hand_reg_s(username):
    async with db_pool.acquire() as conn:
        return await conn.fetchval("SELECT id FROM users WHERE username = $1", username)


async def hand_reg_user(username):
    async with db_pool.acquire() as conn:
        return await conn.fetchval("SELECT id FROM users WHERE username = $1", username)

async def hand_time_reg_proc(db_id):
    async with db_pool.acquire() as conn:
        return await conn.fetchval("SELECT password_salt FROM users WHERE id = $1", db_id)

async def reg_user_proc_hand(db_id):
    async with db_pool.acquire() as conn:
        return await conn.fetchval("SELECT time FROM users WHERE id = $1", db_id)