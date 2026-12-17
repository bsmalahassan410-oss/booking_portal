# الملف ده بيتشغل مرة واحدة بس في الأول عشان يعمل الجداول
import os
import secrets

from database import DB_FILE, FOLDER, connect

if os.path.exists(DB_FILE):
    print('قاعدة البيانات موجودة قبل كده')
else:
    with open(os.path.join(FOLDER, 'schema.sql'), encoding='utf-8') as file:
        sql = file.read()
    conn = connect()
    conn.executescript(sql)
    conn.close()
    print('تم إنشاء الجداول')

# كلمة سر الموقع، لازم تفضل على الجهاز ومتترفعش على النت
key_file = os.path.join(FOLDER, 'secret_key.txt')
if not os.path.exists(key_file):
    with open(key_file, 'w') as file:
        file.write(secrets.token_hex(32))
