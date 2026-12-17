import os
import sqlite3

# مكان ملف قاعدة البيانات
FOLDER = os.path.dirname(os.path.abspath(__file__))
DB_FILE = os.path.join(FOLDER, 'booking.db')


def connect():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row  # للوصول إلى العمود باسمه
    conn.execute('PRAGMA foreign_keys = ON')
    return conn


# ترجع كل الصفوف
def get_all(sql, values=()):
    conn = connect()
    rows = conn.execute(sql, values).fetchall()
    conn.close()
    return rows


# ترجع صفًا واحدًا فقط
def get_one(sql, values=()):
    conn = connect()
    row = conn.execute(sql, values).fetchone()
    conn.close()
    return row


# للإضافة والتعديل والحذف، وترجع رقم الصف الجديد
def run(sql, values=()):
    conn = connect()
    cursor = conn.execute(sql, values)
    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return new_id
