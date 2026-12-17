import os
import secrets
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Flask, abort, flash, redirect, render_template, request, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash

from database import FOLDER, get_all, get_one, run
from translations import ENGLISH

app = Flask(__name__)
app.secret_key = open(os.path.join(FOLDER, 'secret_key.txt')).read()
app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024  # أقصى حجم للصورة 5 ميجا
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'

UPLOADS = os.path.join(FOLDER, 'uploads')

STATUS_NAMES = {
    'pending': 'قيد المراجعة',
    'confirmed': 'مؤكد',
    'rejected': 'مرفوض',
    'cancelled': 'ملغي',
}


# ---------- دوال مساعدة ----------

# الوقت دلوقتي في مصر، مثلاً 2026-12-20 15:30
def time_now():
    return datetime.now(ZoneInfo('Africa/Cairo')).strftime('%Y-%m-%d %H:%M')


# بترجع صاحب الخدمة اللي عامل تسجيل دخول
def current_provider():
    if 'user_id' not in session:
        return None
    return get_one('SELECT * FROM providers WHERE user_id = ?', (session['user_id'],))


# بترجع المدير لو هو اللي عامل تسجيل دخول
def current_admin():
    if 'user_id' not in session:
        return None
    return get_one('SELECT * FROM users WHERE id = ? AND is_admin = 1', (session['user_id'],))


# بتحذف حساب صاحب الخدمة وكل حاجة تبعه
def delete_provider(provider):
    # بنحذف صور الإيصالات الأول
    bookings = get_all('''
        SELECT bookings.receipt FROM bookings
        JOIN slots ON bookings.slot_id = slots.id
        WHERE slots.provider_id = ?
    ''', (provider['id'],))
    for booking in bookings:
        if booking['receipt']:
            path = os.path.join(UPLOADS, booking['receipt'])
            if os.path.exists(path):
                os.remove(path)

    # الترتيب مهم: الجدول اللي مربوط بغيره بيتحذف الأول
    run('DELETE FROM bookings WHERE slot_id IN (SELECT id FROM slots WHERE provider_id = ?)', (provider['id'],))
    run('DELETE FROM slots WHERE provider_id = ?', (provider['id'],))
    run('DELETE FROM services WHERE provider_id = ?', (provider['id'],))
    run('DELETE FROM providers WHERE id = ?', (provider['id'],))
    run('DELETE FROM users WHERE id = ?', (provider['user_id'],))


def phone_is_wrong(phone):
    if len(phone) != 11 or not phone.isdigit() or not phone.startswith('01'):
        return True
    return False


# ---------- اللغة ----------

# بترجع الجملة بالإنجليزي لو المستخدم اختار إنجليزي
@app.template_global()
def t(text):
    if session.get('lang') == 'en' and text in ENGLISH:
        return ENGLISH[text]
    return text


# بترجع الاسم الإنجليزي لو اللغة إنجليزي، ولو مش مكتوب بترجع العربي
@app.template_global()
def choose(arabic, english):
    if session.get('lang') == 'en' and english:
        return english
    return arabic or ''


@app.route('/language/<lang>')
def change_language(lang):
    if lang == 'en':
        session['lang'] = 'en'
    else:
        session['lang'] = 'ar'
    return redirect(request.referrer or '/')


# ---------- صفحات العميل ----------

@app.route('/')
def home():
    search = request.args.get('search', '').strip()
    word = '%' + search + '%'
    providers = get_all('''
        SELECT * FROM providers
        WHERE business_name LIKE ? OR business_name_en LIKE ?
        OR id IN (SELECT provider_id FROM services WHERE name LIKE ? OR name_en LIKE ?)
        ORDER BY business_name
    ''', (word, word, word, word))
    return render_template('home.html', providers=providers, search=search)


@app.route('/provider/<int:provider_id>')
def provider_page(provider_id):
    provider = get_one('SELECT * FROM providers WHERE id = ?', (provider_id,))
    if provider is None:
        abort(404)
    services = get_all('SELECT * FROM services WHERE provider_id = ?', (provider_id,))
    slots = get_all('''
        SELECT * FROM slots
        WHERE provider_id = ? AND date || ' ' || start_time > ?
        ORDER BY date, start_time
    ''', (provider_id, time_now()))
    return render_template('provider.html', provider=provider, services=services, slots=slots)


@app.route('/book/<int:slot_id>', methods=['GET', 'POST'])
def book(slot_id):
    slot = get_one('SELECT * FROM slots WHERE id = ?', (slot_id,))
    if slot is None:
        abort(404)
    provider = get_one('SELECT * FROM providers WHERE id = ?', (slot['provider_id'],))
    services = get_all('SELECT * FROM services WHERE provider_id = ?', (provider['id'],))

    # منع الحجز المزدوج
    if slot['is_booked'] == 1:
        flash('هذا الموعد محجوز بالفعل، يرجى اختيار موعد آخر', 'danger')
        return redirect('/provider/' + str(provider['id']))

    if slot['date'] + ' ' + slot['start_time'] <= time_now():
        flash('انتهى وقت هذا الموعد', 'danger')
        return redirect('/provider/' + str(provider['id']))

    # لو صاحب الخدمة كاتب رقم تحويل يبقى لازم إيصال
    need_payment = False
    if provider['vodafone_cash'] or provider['instapay']:
        need_payment = True

    error = ''
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        phone = request.form.get('phone', '').strip()
        service_id = request.form.get('service_id', '')
        transfer_from = request.form.get('transfer_from', '').strip()
        receipt = request.files.get('receipt')

        service = get_one('SELECT * FROM services WHERE id = ? AND provider_id = ?',
                          (service_id, provider['id']))

        # نوع الصورة من آخر الاسم
        file_type = ''
        if receipt and '.' in receipt.filename:
            file_type = receipt.filename.split('.')[-1].lower()

        if service is None:
            error = 'اختر الخدمة'
        elif name == '':
            error = 'يرجى إدخال الاسم'
        elif phone_is_wrong(phone):
            error = 'يجب أن يتكون رقم الهاتف من 11 رقمًا ويبدأ بـ 01'
        elif need_payment and transfer_from == '':
            error = 'يرجى إدخال الرقم أو العنوان المحوَّل منه'
        elif need_payment and file_type not in ['jpg', 'jpeg', 'png']:
            error = 'يرجى رفع صورة الإيصال بصيغة jpg أو png'
        else:
            token = secrets.token_hex(16)  # كود سري للينك متابعة الحجز
            file_name = ''
            if need_payment:
                file_name = token + '.' + file_type
                receipt.save(os.path.join(UPLOADS, file_name))

            run('UPDATE slots SET is_booked = 1 WHERE id = ?', (slot_id,))
            run('''
                INSERT INTO bookings (slot_id, service_id, customer_name, customer_phone,
                                      amount, transfer_from, receipt, token, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (slot_id, service['id'], name, phone, service['price'],
                  transfer_from, file_name, token, time_now()))
            return redirect('/booking/' + token)

    return render_template('book.html', slot=slot, provider=provider, services=services,
                           need_payment=need_payment, error=error)


@app.route('/booking/<token>')
def booking_status(token):
    booking = get_one('''
        SELECT bookings.*, services.name AS service_name, services.name_en AS service_name_en,
               slots.date, slots.start_time, slots.end_time, providers.id AS provider_id,
               providers.business_name, providers.business_name_en, providers.whatsapp
        FROM bookings
        JOIN services ON bookings.service_id = services.id
        JOIN slots ON bookings.slot_id = slots.id
        JOIN providers ON slots.provider_id = providers.id
        WHERE bookings.token = ?
    ''', (token,))
    if booking is None:
        abort(404)
    return render_template('status.html', booking=booking)


# ---------- تسجيل حساب ودخول وخروج ----------

@app.route('/register', methods=['GET', 'POST'])
def register():
    error = ''
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        business_name = request.form.get('business_name', '').strip()

        old_user = get_one('SELECT * FROM users WHERE username = ?', (username,))
        if username == '' or business_name == '':
            error = 'يرجى إدخال جميع البيانات'
        elif len(password) < 8:
            error = 'يجب ألا تقل كلمة المرور عن 8 أحرف'
        elif old_user is not None:
            error = 'اسم المستخدم مستخدم بالفعل'
        else:
            user_id = run('INSERT INTO users (username, password) VALUES (?, ?)',
                          (username, generate_password_hash(password)))
            run('INSERT INTO providers (user_id, business_name) VALUES (?, ?)',
                (user_id, business_name))
            session['user_id'] = user_id
            flash('تم إنشاء الحساب بنجاح، يمكنك الآن إضافة خدماتك ومواعيدك', 'success')
            return redirect('/dashboard')
    return render_template('register.html', error=error)


@app.route('/login', methods=['GET', 'POST'])
def login():
    error = ''
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        user = get_one('SELECT * FROM users WHERE username = ?', (username,))
        if user is not None and check_password_hash(user['password'], password):
            session['user_id'] = user['id']
            return redirect('/dashboard')
        error = 'اسم المستخدم أو كلمة المرور غير صحيحة'
    return render_template('login.html', error=error)


@app.route('/logout', methods=['POST'])
def logout():
    session.pop('user_id', None)
    return redirect('/')


# ---------- لوحة التحكم ----------

@app.route('/dashboard')
def dashboard():
    if current_admin() is not None:
        return redirect('/admin')
    provider = current_provider()
    if provider is None:
        return redirect('/login')

    services = get_all('SELECT * FROM services WHERE provider_id = ?', (provider['id'],))
    slots = get_all('SELECT * FROM slots WHERE provider_id = ? ORDER BY date DESC, start_time DESC',
                    (provider['id'],))

    # البحث والفلترة في الحجوزات
    search = request.args.get('search', '').strip()
    status = request.args.get('status', '')
    sql = '''
        SELECT bookings.*, services.name AS service_name, services.name_en AS service_name_en,
               slots.date, slots.start_time
        FROM bookings
        JOIN services ON bookings.service_id = services.id
        JOIN slots ON bookings.slot_id = slots.id
        WHERE slots.provider_id = ?
        AND (customer_name LIKE ? OR customer_phone LIKE ?)
    '''
    values = [provider['id'], '%' + search + '%', '%' + search + '%']
    if status != '':
        sql = sql + ' AND bookings.status = ?'
        values.append(status)
    sql = sql + ' ORDER BY bookings.id DESC'
    bookings = get_all(sql, values)

    return render_template('dashboard.html', provider=provider, services=services, slots=slots,
                           bookings=bookings, search=search, status=status,
                           status_names=STATUS_NAMES, now=time_now())


@app.route('/settings', methods=['GET', 'POST'])
def settings():
    provider = current_provider()
    if provider is None:
        return redirect('/login')

    error = ''
    if request.method == 'POST':
        business_name = request.form.get('business_name', '').strip()
        business_name_en = request.form.get('business_name_en', '').strip()
        bio = request.form.get('bio', '').strip()
        bio_en = request.form.get('bio_en', '').strip()
        vodafone_cash = request.form.get('vodafone_cash', '').strip()
        instapay = request.form.get('instapay', '').strip()
        whatsapp = request.form.get('whatsapp', '').strip()

        if business_name == '':
            error = 'يرجى إدخال اسم النشاط'
        elif vodafone_cash != '' and phone_is_wrong(vodafone_cash):
            error = 'رقم فودافون كاش غير صحيح'
        elif whatsapp != '' and phone_is_wrong(whatsapp):
            error = 'رقم واتساب غير صحيح'
        else:
            run('''
                UPDATE providers
                SET business_name = ?, business_name_en = ?, bio = ?, bio_en = ?,
                    vodafone_cash = ?, instapay = ?, whatsapp = ?
                WHERE id = ?
            ''', (business_name, business_name_en, bio, bio_en,
                  vodafone_cash, instapay, whatsapp, provider['id']))
            flash('تم حفظ البيانات بنجاح', 'success')
            return redirect('/dashboard')
    return render_template('settings.html', provider=provider, error=error)


# ---------- الحساب: تغيير اسم المستخدم وكلمة المرور وحذف الحساب ----------

@app.route('/account', methods=['GET', 'POST'])
def account():
    provider = current_provider()
    if provider is None:
        return redirect('/login')

    user = get_one('SELECT * FROM users WHERE id = ?', (provider['user_id'],))
    username = user['username']
    error = ''
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        new_password = request.form.get('new_password', '')

        other_user = get_one('SELECT * FROM users WHERE username = ? AND id != ?', (username, user['id']))
        if not check_password_hash(user['password'], password):
            error = 'كلمة المرور الحالية غير صحيحة'
        elif username == '':
            error = 'يرجى إدخال اسم المستخدم'
        elif other_user is not None:
            error = 'اسم المستخدم مستخدم بالفعل'
        elif new_password != '' and len(new_password) < 8:
            error = 'يجب ألا تقل كلمة المرور عن 8 أحرف'
        else:
            run('UPDATE users SET username = ? WHERE id = ?', (username, user['id']))
            if new_password != '':
                run('UPDATE users SET password = ? WHERE id = ?',
                    (generate_password_hash(new_password), user['id']))
            flash('تم حفظ البيانات بنجاح', 'success')
            return redirect('/dashboard')
    return render_template('account.html', provider=provider, username=username, error=error)


@app.route('/account/delete', methods=['POST'])
def delete_account():
    provider = current_provider()
    if provider is None:
        return redirect('/login')

    user = get_one('SELECT * FROM users WHERE id = ?', (provider['user_id'],))
    if not check_password_hash(user['password'], request.form.get('password', '')):
        flash('كلمة المرور الحالية غير صحيحة', 'danger')
        return redirect('/account')

    delete_provider(provider)
    session.pop('user_id', None)
    flash('تم حذف الحساب', 'success')
    return redirect('/')


# ---------- لوحة الإدارة (للمدير بس) ----------

ADMIN_TABLES = {
    'users': 'المستخدمون',
    'providers': 'مقدمو الخدمات',
    'services': 'الخدمات',
    'slots': 'المواعيد',
    'bookings': 'الحجوزات',
}


STATUS_COLORS = {
    'قيد المراجعة': 'text-bg-warning',
    'مؤكد': 'text-bg-success',
    'مرفوض': 'text-bg-danger',
    'ملغي': 'text-bg-secondary',
    'متاح': 'text-bg-success',
    'محجوز': 'text-bg-secondary',
}


# بترجع جملة SQL بتاعة الجدول، ومعاها الأسامي بدل الأرقام عن طريق JOIN
def admin_sql(table):
    business = 'providers.business_name'
    service = 'services.name'
    if session.get('lang') == 'en':
        # الاسم الإنجليزي، ولو فاضي بنجيب العربي
        business = "COALESCE(NULLIF(providers.business_name_en, ''), providers.business_name)"
        service = "COALESCE(NULLIF(services.name_en, ''), services.name)"

    if table == 'users':
        return f'''
            SELECT users.id AS "الرقم", username AS "اسم المستخدم", {business} AS "النشاط",
                   CASE is_admin WHEN 1 THEN 'مدير' ELSE 'مقدم خدمة' END AS "نوع الحساب"
            FROM users LEFT JOIN providers ON providers.user_id = users.id
            ORDER BY users.id DESC'''
    if table == 'providers':
        return f'''
            SELECT providers.id AS "الرقم", {business} AS "النشاط",
                   (SELECT COUNT(*) FROM services WHERE provider_id = providers.id) AS "عدد الخدمات",
                   (SELECT COUNT(*) FROM slots WHERE provider_id = providers.id) AS "عدد المواعيد",
                   vodafone_cash AS "فودافون كاش", whatsapp AS "واتساب"
            FROM providers ORDER BY providers.id DESC'''
    if table == 'services':
        return f'''
            SELECT services.id AS "الرقم", {service} AS "الخدمة", {business} AS "النشاط",
                   price AS "السعر (جنيه)", duration AS "المدة (بالدقائق)"
            FROM services JOIN providers ON services.provider_id = providers.id
            ORDER BY services.id DESC'''
    if table == 'slots':
        return f'''
            SELECT slots.id AS "الرقم", {business} AS "النشاط", date AS "التاريخ",
                   start_time AS "وقت البداية", end_time AS "وقت النهاية",
                   CASE is_booked WHEN 1 THEN 'محجوز' ELSE 'متاح' END AS "الحالة"
            FROM slots JOIN providers ON slots.provider_id = providers.id
            ORDER BY date DESC, start_time DESC'''
    return f'''
        SELECT bookings.id AS "الرقم", customer_name AS "العميل", customer_phone AS "رقم الهاتف",
               {business} AS "النشاط", {service} AS "الخدمة",
               slots.date || ' ' || slots.start_time AS "الموعد", amount AS "السعر (جنيه)",
               CASE status WHEN 'pending' THEN 'قيد المراجعة' WHEN 'confirmed' THEN 'مؤكد'
                           WHEN 'rejected' THEN 'مرفوض' ELSE 'ملغي' END AS "الحالة"
        FROM bookings
        JOIN slots ON bookings.slot_id = slots.id
        JOIN services ON bookings.service_id = services.id
        JOIN providers ON slots.provider_id = providers.id
        ORDER BY bookings.id DESC'''


@app.route('/admin')
def admin():
    if current_admin() is None:
        return redirect('/login')

    table = request.args.get('table', 'bookings')
    if table not in ADMIN_TABLES:
        abort(404)

    # عدد الصفوف في كل جدول
    counts = {}
    for name in ADMIN_TABLES:
        counts[name] = get_one('SELECT COUNT(*) AS total FROM ' + name)['total']

    pending = get_one("SELECT COUNT(*) AS total FROM bookings WHERE status = 'pending'")['total']
    confirmed = get_one("SELECT COUNT(*) AS total FROM bookings WHERE status = 'confirmed'")['total']
    free_slots = get_one('SELECT COUNT(*) AS total FROM slots WHERE is_booked = 0')['total']
    summary = [
        ('كل الحجوزات', counts['bookings']),
        ('حجوزات قيد المراجعة', pending),
        ('حجوزات مؤكدة', confirmed),
        ('مواعيد غير محجوزة', free_slots),
    ]

    # البحث: بنشوف الكلمة موجودة في أي خانة من الصف
    search = request.args.get('search', '').strip()
    all_rows = get_all(admin_sql(table))
    columns = []
    if all_rows:
        columns = all_rows[0].keys()
    rows = []
    for row in all_rows:
        text = ''
        for column in columns:
            text = text + ' ' + str(t(row[column]))
        if search.lower() in text.lower():
            rows.append(row)

    return render_template('admin.html', tables=ADMIN_TABLES, table=table, counts=counts, summary=summary,
                           columns=columns, rows=rows, colors=STATUS_COLORS, search=search)


# المدير يغير كلمة مرور صاحب خدمة نسيها
@app.route('/admin/user/<int:user_id>', methods=['GET', 'POST'])
def admin_user(user_id):
    if current_admin() is None:
        return redirect('/login')
    user = get_one('SELECT * FROM users WHERE id = ? AND is_admin = 0', (user_id,))
    if user is None:
        abort(404)
    provider = get_one('SELECT * FROM providers WHERE user_id = ?', (user_id,))

    error = ''
    if request.method == 'POST':
        new_password = request.form.get('new_password', '')
        if len(new_password) < 8:
            error = 'يجب ألا تقل كلمة المرور عن 8 أحرف'
        else:
            run('UPDATE users SET password = ? WHERE id = ?', (generate_password_hash(new_password), user_id))
            flash('تم حفظ البيانات بنجاح', 'success')
            return redirect('/admin?table=users')
    return render_template('admin_user.html', user=user, provider=provider, error=error)


@app.route('/admin/user/<int:user_id>/delete', methods=['POST'])
def admin_delete_user(user_id):
    if current_admin() is None:
        return redirect('/login')
    provider = get_one('SELECT * FROM providers WHERE user_id = ?', (user_id,))
    if provider is None:
        abort(404)
    delete_provider(provider)
    flash('تم حذف الحساب', 'success')
    return redirect('/admin?table=users')


# ---------- الخدمات: إضافة وتعديل وحذف ----------

def check_service(name, price, duration):
    if name == '':
        return 'يرجى إدخال اسم الخدمة'
    if not price.isdigit():
        return 'يجب أن يكون السعر رقمًا صحيحًا'
    if not duration.isdigit() or int(duration) < 5 or int(duration) > 600:
        return 'يجب أن تكون المدة بين 5 و600 دقيقة'
    return ''


@app.route('/service/add', methods=['GET', 'POST'])
def add_service():
    provider = current_provider()
    if provider is None:
        return redirect('/login')

    error = ''
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        name_en = request.form.get('name_en', '').strip()
        price = request.form.get('price', '')
        duration = request.form.get('duration', '')
        error = check_service(name, price, duration)
        if error == '':
            run('INSERT INTO services (provider_id, name, name_en, price, duration) VALUES (?, ?, ?, ?, ?)',
                (provider['id'], name, name_en, int(price), int(duration)))
            flash('تمت إضافة الخدمة', 'success')
            return redirect('/dashboard')
    return render_template('service_form.html', title='إضافة خدمة', service=None, error=error)


@app.route('/service/edit/<int:service_id>', methods=['GET', 'POST'])
def edit_service(service_id):
    provider = current_provider()
    if provider is None:
        return redirect('/login')
    service = get_one('SELECT * FROM services WHERE id = ? AND provider_id = ?',
                      (service_id, provider['id']))
    if service is None:
        abort(404)

    error = ''
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        name_en = request.form.get('name_en', '').strip()
        price = request.form.get('price', '')
        duration = request.form.get('duration', '')
        error = check_service(name, price, duration)
        if error == '':
            run('UPDATE services SET name = ?, name_en = ?, price = ?, duration = ? WHERE id = ?',
                (name, name_en, int(price), int(duration), service_id))
            flash('تم تعديل الخدمة', 'success')
            return redirect('/dashboard')
    return render_template('service_form.html', title='تعديل الخدمة', service=service, error=error)


@app.route('/service/delete/<int:service_id>', methods=['POST'])
def delete_service(service_id):
    provider = current_provider()
    if provider is None:
        return redirect('/login')

    booking = get_one('SELECT * FROM bookings WHERE service_id = ?', (service_id,))
    if booking is not None:
        flash('لا يمكن حذف خدمة مرتبطة بحجوزات', 'danger')
    else:
        run('DELETE FROM services WHERE id = ? AND provider_id = ?', (service_id, provider['id']))
        flash('تم حذف الخدمة', 'success')
    return redirect('/dashboard')


# ---------- المواعيد: إضافة وتعديل وحذف ----------

def check_slot(provider_id, slot_id, date, start_time, end_time):
    if date == '' or start_time == '' or end_time == '':
        return 'يرجى إدخال التاريخ والوقت'
    if end_time <= start_time:
        return 'يجب أن يكون وقت النهاية بعد وقت البداية'
    if date + ' ' + start_time <= time_now():
        return 'لا يمكن إضافة موعد في وقت سابق'
    # نشوف لو فيه ميعاد تاني في نفس الوقت
    other = get_one('''
        SELECT * FROM slots
        WHERE provider_id = ? AND id != ? AND date = ? AND start_time < ? AND end_time > ?
    ''', (provider_id, slot_id, date, end_time, start_time))
    if other is not None:
        return 'يوجد موعد آخر في الوقت نفسه'
    return ''


@app.route('/slot/add', methods=['GET', 'POST'])
def add_slot():
    provider = current_provider()
    if provider is None:
        return redirect('/login')

    error = ''
    if request.method == 'POST':
        date = request.form.get('date', '')
        start_time = request.form.get('start_time', '')
        end_time = request.form.get('end_time', '')
        error = check_slot(provider['id'], 0, date, start_time, end_time)
        if error == '':
            run('INSERT INTO slots (provider_id, date, start_time, end_time) VALUES (?, ?, ?, ?)',
                (provider['id'], date, start_time, end_time))
            flash('تمت إضافة الموعد', 'success')
            return redirect('/dashboard')
    return render_template('slot_form.html', title='إضافة موعد', slot=None, error=error)


@app.route('/slot/edit/<int:slot_id>', methods=['GET', 'POST'])
def edit_slot(slot_id):
    provider = current_provider()
    if provider is None:
        return redirect('/login')
    slot = get_one('SELECT * FROM slots WHERE id = ? AND provider_id = ?', (slot_id, provider['id']))
    if slot is None:
        abort(404)
    booking = get_one('SELECT * FROM bookings WHERE slot_id = ?', (slot_id,))
    if booking is not None:
        flash('لا يمكن تعديل موعد مرتبط بحجز', 'danger')
        return redirect('/dashboard')

    error = ''
    if request.method == 'POST':
        date = request.form.get('date', '')
        start_time = request.form.get('start_time', '')
        end_time = request.form.get('end_time', '')
        error = check_slot(provider['id'], slot_id, date, start_time, end_time)
        if error == '':
            run('UPDATE slots SET date = ?, start_time = ?, end_time = ? WHERE id = ?',
                (date, start_time, end_time, slot_id))
            flash('تم تعديل الموعد', 'success')
            return redirect('/dashboard')
    return render_template('slot_form.html', title='تعديل الموعد', slot=slot, error=error)


@app.route('/slot/delete/<int:slot_id>', methods=['POST'])
def delete_slot(slot_id):
    provider = current_provider()
    if provider is None:
        return redirect('/login')

    booking = get_one('SELECT * FROM bookings WHERE slot_id = ?', (slot_id,))
    if booking is not None:
        flash('لا يمكن حذف موعد مرتبط بحجز', 'danger')
    else:
        run('DELETE FROM slots WHERE id = ? AND provider_id = ?', (slot_id, provider['id']))
        flash('تم حذف الموعد', 'success')
    return redirect('/dashboard')


# ---------- الحجوزات: تأكيد ورفض وإلغاء ----------

# بترجع الحجز لو تبع صاحب الخدمة ده بس
def get_my_booking(booking_id, provider_id):
    return get_one('''
        SELECT bookings.* FROM bookings
        JOIN slots ON bookings.slot_id = slots.id
        WHERE bookings.id = ? AND slots.provider_id = ?
    ''', (booking_id, provider_id))


@app.route('/booking/<int:booking_id>/<action>', methods=['POST'])
def change_booking(booking_id, action):
    provider = current_provider()
    if provider is None:
        return redirect('/login')
    booking = get_my_booking(booking_id, provider['id'])
    if booking is None:
        abort(404)

    if action == 'confirm' and booking['status'] == 'pending':
        run("UPDATE bookings SET status = 'confirmed' WHERE id = ?", (booking_id,))
        flash('تم تأكيد الحجز', 'success')
    elif action == 'reject' and booking['status'] == 'pending':
        run("UPDATE bookings SET status = 'rejected' WHERE id = ?", (booking_id,))
        run('UPDATE slots SET is_booked = 0 WHERE id = ?', (booking['slot_id'],))
        flash('تم رفض الحجز وأصبح الموعد متاحًا', 'success')
    elif action == 'cancel' and booking['status'] == 'confirmed':
        run("UPDATE bookings SET status = 'cancelled' WHERE id = ?", (booking_id,))
        run('UPDATE slots SET is_booked = 0 WHERE id = ?', (booking['slot_id'],))
        flash('تم إلغاء الحجز وأصبح الموعد متاحًا', 'success')
    return redirect('/dashboard')


# صورة الإيصال لصاحب الخدمة بس
@app.route('/receipt/<int:booking_id>')
def receipt(booking_id):
    provider = current_provider()
    if provider is None:
        return redirect('/login')
    booking = get_my_booking(booking_id, provider['id'])
    if booking is None or not booking['receipt']:
        abort(404)
    return send_from_directory(UPLOADS, booking['receipt'])


if __name__ == '__main__':
    app.run(debug=True)
