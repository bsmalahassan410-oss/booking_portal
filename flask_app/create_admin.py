# ينشئ هذا الملف حساب المدير، ويُشغَّل من Terminal فقط
from getpass import getpass

from werkzeug.security import generate_password_hash

from database import get_one, run

username = input('Admin username: ').strip()
password = getpass('Password (hidden while typing): ')
password2 = getpass('Password again: ')

if username == '' or len(password) < 8:
    print('ERROR: the password must be at least 8 characters')
elif password != password2:
    print('ERROR: the two passwords are different')
elif get_one('SELECT * FROM users WHERE username = ?', (username,)) is not None:
    print('ERROR: this username is already taken')
else:
    run('INSERT INTO users (username, password, is_admin) VALUES (?, ?, 1)',
        (username, generate_password_hash(password)))
    print('DONE: the admin account is ready')
