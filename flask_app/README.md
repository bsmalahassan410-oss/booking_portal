# بوابة الحجز الذكية (نسخة Flask)

موقع حجز مواعيد لأصحاب الخدمات، معمول بـ Python و Flask و SQLite.

## التشغيل

```
pip install -r requirements.txt
python create_db.py
python app.py
```

وبعدها افتح http://127.0.0.1:5000

## الملفات

- `app.py`: صفحات الموقع
- `database.py`: الاتصال بقاعدة البيانات
- `schema.sql`: الجداول
- `create_db.py`: بيعمل قاعدة البيانات (مرة واحدة بس)
- `create_admin.py`: بيعمل حساب المدير، وبعدها ادخل على `/admin`
- `translations.py`: الجمل العربي وترجمتها الإنجليزي
- `templates`: صفحات HTML
