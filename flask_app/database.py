import os
import sqlite3

# مكان ملف قاعدة البيانات
FOLDER = os.path.dirname(os.path.abspath(__file__))
DB_FILE = os.path.join(FOLDER, 'booking.db')


def connect():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row  # عشان نكتب row['name'] بدل row[0]
    conn.execute('PRAGMA foreign_keys = ON')
    return conn


# بترجع كل الصفوف
def get_all(sql, values=()):
    conn = connect()
    rows = conn.execute(sql, values).fetchall()
    conn.close()
    return rows


# بترجع صف واحد بس، أو None لو مش موجود
def get_one(sql, values=()):
    conn = connect()
    row = conn.execute(sql, values).fetchone()
    conn.close()
    return row


# للإضافة والتعديل والحذف، وبترجع رقم الصف الجديد
def run(sql, values=()):
    conn = connect()
    cursor = conn.execute(sql, values)
    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return new_id
