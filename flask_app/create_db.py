# يُشغَّل هذا الملف مرة واحدة لإنشاء الجداول
import os
import secrets

from database import DB_FILE, FOLDER, connect

if os.path.exists(DB_FILE):
    print('قاعدة البيانات موجودة بالفعل')
else:
    with open(os.path.join(FOLDER, 'schema.sql'), encoding='utf-8') as file:
        sql = file.read()
    conn = connect()
    conn.executescript(sql)
    conn.close()
    print('تم إنشاء الجداول')

# المفتاح السري للموقع، يبقى على الجهاز ولا يُرفع على الإنترنت
key_file = os.path.join(FOLDER, 'secret_key.txt')
if not os.path.exists(key_file):
    with open(key_file, 'w') as file:
        file.write(secrets.token_hex(32))
