import os
from dotenv import load_dotenv

load_dotenv("env")


TOKEN = os.getenv('BOT_TOKEN')
ID_CHAT = os.getenv('ID_CHAT')
LINK = os.getenv("LINK")
DATABASE_URL = os.getenv('DATABASE_URL')
PROVIDER_TOKEN = os.getenv("PROVIDER_TOKEN")

super_admin_str = os.getenv('SUPER_ADMIN_IDS', '')
SUPER_ADMIN_IDS = [int(x.strip()) for x in super_admin_str.split(',') if x.strip()]