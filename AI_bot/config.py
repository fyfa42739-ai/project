import os
from dotenv import load_dotenv


load_dotenv()


SUPER_ADMIN_IDS = [int(x.strip()) for x in os.getenv('SUPER_ADMIN_IDS').split(',') if x.strip()]
TOKEN = os.getenv('BOT_TOKEN')
KEY = os.getenv('KEY')
PROV_TOKEN = os.getenv('PROV_TOKEN')

PG_USER = os.getenv('PG_USER')
PG_PASSWORD = os.getenv('PG_PASSWORD')
PG_DATABASE = os.getenv('PG_DATABASE')
PG_HOST = os.getenv('PG_HOST', '127.0.0.1')
PG_PORT = int(os.getenv('PG_PORT', 5432))