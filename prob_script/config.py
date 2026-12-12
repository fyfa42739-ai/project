import os
from dotenv import load_dotenv


load_dotenv("env")

# ===== ОСНОВНЫЕ НАСТРОЙКИ =====
TOKEN = os.getenv('BOT_TOKEN')
PEPPER = os.getenv('PEPPER')
PROVIDER_TOKEN = os.getenv("PROVIDER_TOKEN")

super_admin_str = os.getenv('SUPER_ADMIN_IDS', '')
SUPER_ADMIN_IDS = [int(x.strip()) for x in super_admin_str.split(',') if x.strip()]

# ===== НАСТРОЙКИ POSTGRESQL =====
PG_USER = os.getenv('PG_USER')
PG_PASSWORD = os.getenv('PG_PASSWORD')
PG_DATABASE = os.getenv('PG_DATABASE')
PG_HOST = os.getenv('PG_HOST', '127.0.0.1')
PG_PORT = int(os.getenv('PG_PORT', 5432))
