"""لينكات واتساب (wa.me): مجانية ومن غير أي API.
اللينك بيفتح شات برسالة جاهزة، والمستخدم هو اللي بيدوس إرسال."""
from urllib.parse import quote


def whatsapp_url(number, text=''):
    """01012345678 -> https://wa.me/201012345678?text=..."""
    if not number:
        return ''
    digits = ''.join(ch for ch in number if ch.isdigit())
    if digits.startswith('0'):
        digits = '2' + digits  # كود مصر
    return f'https://wa.me/{digits}' + (f'?text={quote(text)}' if text else '')
