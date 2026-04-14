import sqlite3
import json
import bcrypt
import secrets
import os
import csv
import io
import random
import string
from datetime import datetime, timedelta
from functools import wraps
from flask import Flask, render_template, request, jsonify, session, redirect, url_for, send_file, make_response
from flask_cors import CORS
import pandas as pd
from werkzeug.utils import secure_filename
from io import BytesIO
from PIL import Image as PILImage
import psycopg2
from psycopg2.extras import RealDictCursor
from supabase import create_client, Client

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', secrets.token_hex(32))
CORS(app, origins=os.environ.get('CORS_ORIGINS', '*').split(','))

# ==================== SUPABASE CONFIGURATION ====================
SUPABASE_URL = os.environ.get('SUPABASE_URL', 'https://zixwptlhqimlvwtbgrst.supabase.co')
SUPABASE_KEY = os.environ.get('SUPABASE_KEY', 'sb_publishable_qoTzCrzdOgepE0TGzb_9GQ_jPI-_H3m')
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

# ==================== SECURITY HEADERS ====================
@app.after_request
def add_security_headers(response):
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['X-XSS-Protection'] = '1; mode=block'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    response.headers['Permissions-Policy'] = 'geolocation=(), microphone=(), camera=()'
    return response

# Configuration
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, 'data')
DB_PATH = os.path.join(DATA_DIR, 'exam_system.db')
IMAGES_DIR = os.path.join(DATA_DIR, 'images')
PROFILE_IMAGES_DIR = os.path.join(IMAGES_DIR, 'profiles')
UPLOAD_FOLDER = os.path.join(IMAGES_DIR, 'uploads')
ALLOWED_EXTENSIONS = {'pdf', 'png', 'jpg', 'jpeg', 'gif', 'doc', 'docx', 'xlsx', 'txt', 'csv'}

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(IMAGES_DIR, exist_ok=True)
os.makedirs(PROFILE_IMAGES_DIR, exist_ok=True)
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

# ==================== DATABASE CONNECTION (PostgreSQL via Supabase) ====================
def get_db():
    """Get PostgreSQL database connection from Supabase"""
    try:
        conn = psycopg2.connect(
            os.environ.get('DATABASE_URL'),
            cursor_factory=RealDictCursor,
            sslmode='require'
        )
        return conn
    except Exception as e:
        print(f"PostgreSQL connection error: {e}")
        # Fallback to SQLite for development
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        return conn

# ==================== SUPABASE STORAGE FUNCTIONS ====================
def upload_to_supabase(file, bucket_name, file_path):
    """Upload file to Supabase Storage"""
    try:
        file.seek(0)
        response = supabase.storage.from_(bucket_name).upload(
            file_path,
            file.read(),
            {"content-type": file.content_type}
        )
        public_url = supabase.storage.from_(bucket_name).get_public_url(file_path)
        return public_url
    except Exception as e:
        print(f"Upload error: {e}")
        return None

def delete_from_supabase(bucket_name, file_path):
    """Delete file from Supabase Storage"""
    try:
        supabase.storage.from_(bucket_name).remove([file_path])
        return True
    except Exception as e:
        print(f"Delete error: {e}")
        return False

# ==================== FIXED STUDENT ID GENERATION ====================
def generate_student_id(class_name):
    """Generate student ID like 90001, 90002 for class 9, 100001 for class 10"""
    conn = get_db()
    cursor = conn.cursor()
    
    prefix = str(class_name).strip()
    
    # Find last used ID for this class
    cursor.execute(
        "SELECT student_id FROM students WHERE student_id LIKE %s AND is_deleted = 0 ORDER BY CAST(SUBSTRING(student_id, %s) AS INTEGER) DESC LIMIT 1",
        (f'{prefix}%', len(prefix) + 1)
    )
    last = cursor.fetchone()
    conn.close()
    
    if last:
        numeric_part = last['student_id'][len(prefix):]
        last_num = int(numeric_part) if numeric_part else 0
        new_num = last_num + 1
    else:
        new_num = 1
    
    return f"{prefix}{new_num:04d}"

# ==================== DECORATORS ====================
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('student_id') and not session.get('admin_id'):
            return redirect(url_for('login_page'))
        return f(*args, **kwargs)
    return decorated

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('admin_id'):
            return jsonify({'success': False, 'message': 'Unauthorized'}), 401
        return f(*args, **kwargs)
    return decorated

# ==================== PAGE ROUTES ====================
@app.route('/')
def index():
    return render_template('index.html')

@app.route('/login')
def login_page():
    if session.get('student_id') or session.get('admin_id'):
        return redirect(url_for('dashboard'))
    return render_template('login.html')

@app.route('/dashboard')
@login_required
def dashboard():
    return render_template('dashboard.html', 
                         is_admin=session.get('admin_id') is not None,
                         student_id=session.get('student_id'),
                         student_name=session.get('student_name'))

@app.route('/schedule')
def schedule():
    return render_template('schedule.html')

@app.route('/result')
def result():
    return render_template('result.html')

@app.route('/contact')
def contact():
    return render_template('contact.html')

@app.route('/admin/students')
@admin_required
def students_page():
    return render_template('students.html', is_admin=True)

@app.route('/admin/exams')
@admin_required
def exams_page():
    return render_template('exams.html', is_admin=True)

@app.route('/student/exams')
@login_required
def student_exams_page():
    if session.get('admin_id'):
        return redirect(url_for('exams_page'))
    return render_template('student_exams.html', is_admin=False)

@app.route('/exam/<exam_id>')
@login_required
def take_exam_page(exam_id):
    if session.get('admin_id'):
        return redirect(url_for('exams_page'))
    return render_template('take_exam.html', exam_id=exam_id)

@app.route('/exam/<exam_id>/results')
@login_required
def exam_results_page(exam_id):
    return render_template('exam_results.html', exam_id=exam_id)

@app.route('/leaderboard')
@login_required
def leaderboard_page():
    return render_template('leaderboard.html', is_admin=session.get('admin_id') is not None)

@app.route('/profile')
@login_required
def profile_page():
    return render_template('profile.html', is_admin=session.get('admin_id') is not None)

@app.route('/fees')
@login_required
def fees_page():
    return render_template('fees.html', is_admin=session.get('admin_id') is not None)

@app.route('/admin/messages')
@admin_required
def messages_page():
    return render_template('messages.html', is_admin=True)

@app.route('/admin/schedule')
@admin_required
def manage_schedule_page():
    return render_template('manage_schedule.html', is_admin=True)

# ==================== API ROUTES ====================

@app.route('/api/login', methods=['POST'])
def api_login():
    data = request.get_json()
    username = data.get('username', '').strip()
    password = data.get('password', '')
    
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute('SELECT * FROM admins WHERE username = %s AND is_active = 1', (username,))
    admin = cursor.fetchone()
    
    if admin:
        if bcrypt.checkpw(password.encode('utf-8'), admin['password_hash'].encode('utf-8')):
            session.clear()
            session['admin_id'] = admin['user_id']
            session['admin_username'] = admin['username']
            session['admin_name'] = admin['name']
            session['user_type'] = 'admin'
            session.permanent = True
            conn.close()
            return jsonify({'success': True, 'is_admin': True, 'redirect': '/dashboard'})
    
    cursor.execute('SELECT s.*, sc.password_hash FROM students s JOIN student_credentials sc ON s.student_id = sc.student_id WHERE s.student_id = %s AND s.is_deleted = 0', (username,))
    student = cursor.fetchone()
    
    if student and bcrypt.checkpw(password.encode('utf-8'), student['password_hash'].encode('utf-8')):
        session.clear()
        session['student_id'] = student['student_id']
        session['student_name'] = student['name']
        session['student_class'] = student['class']
        session['user_type'] = 'student'
        session.permanent = True
        conn.close()
        return jsonify({'success': True, 'is_admin': False, 'redirect': '/dashboard'})
    
    conn.close()
    return jsonify({'success': False, 'message': 'ভুল ইউজারনেম বা পাসওয়ার্ড'})

@app.route('/api/logout', methods=['POST'])
def api_logout():
    session.clear()
    return jsonify({'success': True})

@app.route('/api/profile', methods=['GET'])
@login_required
def get_profile():
    conn = get_db()
    cursor = conn.cursor()
    
    if session.get('student_id'):
        cursor.execute('SELECT * FROM students WHERE student_id = %s', (session['student_id'],))
        student = dict(cursor.fetchone() or {})
        cursor.execute('SELECT xp, level FROM student_xp WHERE student_id = %s', (session['student_id'],))
        xp_data = cursor.fetchone()
        student['xp'] = xp_data['xp'] if xp_data else 0
        student['level'] = xp_data['level'] if xp_data else 1
        cursor.execute('SELECT COUNT(*) as total, AVG(percentage) as avg FROM exam_attempts WHERE student_id = %s', (session['student_id'],))
        stats = cursor.fetchone()
        student['total_exams'] = stats['total'] or 0 if stats else 0
        student['average_score'] = round(stats['avg'] or 0, 2) if stats else 0
        student['passed_exams'] = cursor.execute('SELECT COUNT(*) as count FROM exam_attempts WHERE student_id = %s AND passed = 1', (session['student_id'],)).fetchone()['count'] or 0
        cursor.execute('SELECT COUNT(*) as count FROM student_badges WHERE student_id = %s', (session['student_id'],))
        student['badges_count'] = cursor.fetchone()['count'] or 0
        conn.close()
        return jsonify(student)
    else:
        cursor.execute('SELECT * FROM admins WHERE user_id = %s', (session['admin_id'],))
        admin = dict(cursor.fetchone() or {})
        conn.close()
        return jsonify({'name': admin.get('name', 'Admin'), 'username': admin.get('username', 'admin'), 'email': admin.get('email', ''), 'profile_image': admin.get('profile_image', ''), 'user_type': 'admin'})

@app.route('/api/profile/update', methods=['POST'])
@login_required
def update_profile():
    data = request.get_json()
    conn = get_db()
    cursor = conn.cursor()
    
    if session.get('student_id'):
        cursor.execute('''
            UPDATE students SET name = %s, email = %s, contact = %s, address = %s, guardian_name = %s, guardian_phone = %s
            WHERE student_id = %s
        ''', (data.get('name'), data.get('email'), data.get('contact'), data.get('address'), 
              data.get('guardian_name'), data.get('guardian_phone'), session['student_id']))
        session['student_name'] = data.get('name')
    else:
        cursor.execute('UPDATE admins SET name = %s, email = %s, username = %s WHERE user_id = %s',
                      (data.get('name'), data.get('email'), data.get('username'), session['admin_id']))
    
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'message': 'প্রোফাইল আপডেট হয়েছে'})

@app.route('/api/profile/change-password', methods=['POST'])
@login_required
def change_password():
    data = request.get_json()
    current = data.get('current_password')
    new_pass = data.get('new_password')
    
    if len(new_pass) < 4:
        return jsonify({'success': False, 'message': 'পাসওয়ার্ড কমপক্ষে ৪ অক্ষরের হতে হবে'})
    
    conn = get_db()
    cursor = conn.cursor()
    
    if session.get('student_id'):
        cursor.execute('SELECT password_hash FROM student_credentials WHERE student_id = %s', (session['student_id'],))
        stored = cursor.fetchone()
        if stored and bcrypt.checkpw(current.encode('utf-8'), stored['password_hash'].encode('utf-8')):
            new_hash = bcrypt.hashpw(new_pass.encode('utf-8'), bcrypt.gensalt())
            cursor.execute('UPDATE student_credentials SET password_hash = %s WHERE student_id = %s', (new_hash.decode('utf-8'), session['student_id']))
            conn.commit()
            conn.close()
            return jsonify({'success': True, 'message': 'পাসওয়ার্ড পরিবর্তন হয়েছে'})
    else:
        cursor.execute('SELECT password_hash FROM admins WHERE user_id = %s', (session['admin_id'],))
        stored = cursor.fetchone()
        if stored and bcrypt.checkpw(current.encode('utf-8'), stored['password_hash'].encode('utf-8')):
            new_hash = bcrypt.hashpw(new_pass.encode('utf-8'), bcrypt.gensalt())
            cursor.execute('UPDATE admins SET password_hash = %s WHERE user_id = %s', (new_hash.decode('utf-8'), session['admin_id']))
            conn.commit()
            conn.close()
            return jsonify({'success': True, 'message': 'পাসওয়ার্ড পরিবর্তন হয়েছে'})
    
    conn.close()
    return jsonify({'success': False, 'message': 'বর্তমান পাসওয়ার্ড ভুল'})

# ==================== PROFILE IMAGE UPLOAD TO SUPABASE ====================
@app.route('/api/upload-profile-image', methods=['POST'])
@login_required
def upload_profile_image():
    if 'file' not in request.files:
        return jsonify({'success': False, 'message': 'No file uploaded'})
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'success': False, 'message': 'No file selected'})
    
    if file and allowed_file(file.filename):
        ext = file.filename.rsplit('.', 1)[1].lower()
        user_id = session.get('student_id') or session.get('admin_id')
        filename = secure_filename(f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{user_id}.{ext}")
        file_path = f"profiles/{filename}"
        
        # Upload to Supabase Storage
        public_url = upload_to_supabase(file, 'profile-images', file_path)
        
        if public_url:
            conn = get_db()
            cursor = conn.cursor()
            
            if session.get('student_id'):
                cursor.execute('UPDATE students SET profile_image = %s WHERE student_id = %s', (public_url, session['student_id']))
            else:
                cursor.execute('UPDATE admins SET profile_image = %s WHERE user_id = %s', (public_url, session['admin_id']))
            
            conn.commit()
            conn.close()
            return jsonify({'success': True, 'image_url': public_url})
    
    return jsonify({'success': False, 'message': 'Invalid file type'})

# ==================== INVOICE ====================
@app.route('/api/invoice/<student_id>/<int:month>/<int:year>')
@login_required
def generate_invoice(student_id, month, year):
    if session.get('student_id') and session.get('student_id') != student_id and not session.get('admin_id'):
        return jsonify({'success': False, 'message': 'Unauthorized'}), 401
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM students WHERE student_id = %s', (student_id,))
    student = cursor.fetchone()
    cursor.execute('SELECT * FROM fees_records WHERE student_id = %s AND month = %s AND year = %s', (student_id, month, year))
    fee = cursor.fetchone()
    conn.close()
    
    if not student or not fee:
        return "Data not found", 404
    
    month_names = ['', 'জানুয়ারি', 'ফেব্রুয়ারি', 'মার্চ', 'এপ্রিল', 'মে', 'জুন', 
                   'জুলাই', 'আগস্ট', 'সেপ্টেম্বর', 'অক্টোবর', 'নভেম্বর', 'ডিসেম্বর']
    
    return render_template('invoice.html', 
                         logo_url=url_for('static', filename='images/logo.png', _external=True),
                         student_name=student['name'],
                         student_id=student['student_id'],
                         student_class=student['class'],
                         month_name=month_names[month],
                         year=year,
                         amount=fee['amount'],
                         contact=student['contact'] or 'N/A',
                         payment_date=fee['paid_date'][:10] if fee['paid_date'] else datetime.now().strftime('%Y-%m-%d'))

# ==================== STUDENT MANAGEMENT ====================
@app.route('/api/students', methods=['GET'])
@admin_required
def get_students():
    class_filter = request.args.get('class', '')
    conn = get_db()
    cursor = conn.cursor()
    
    query = '''
        SELECT s.*, COALESCE(sx.xp, 0) as xp, COALESCE(sx.level, 1) as level, 
               (SELECT COUNT(*) FROM exam_attempts WHERE student_id = s.student_id) as exams_taken 
        FROM students s 
        LEFT JOIN student_xp sx ON s.student_id = sx.student_id 
        WHERE s.is_deleted = 0
    '''
    params = []
    if class_filter and class_filter != 'all':
        query += ' AND s.class = %s'
        params.append(class_filter)
    query += ' ORDER BY s.student_id'
    
    cursor.execute(query, params)
    students = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify(students)

@app.route('/api/students', methods=['POST'])
@admin_required
def add_student():
    data = request.get_json()
    class_name = data.get('class')
    student_id = generate_student_id(class_name)
    password = '123456'
    password_hash = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt())
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO students (student_id, name, class, email, contact, address, guardian_name, guardian_phone, admission_year) 
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
    ''', (student_id, data['name'], class_name, data.get('email', ''), data.get('contact', ''),
          data.get('address', ''), data.get('guardian_name', ''), data.get('guardian_phone', ''), 2026))
    cursor.execute('INSERT INTO student_credentials (student_id, password_hash) VALUES (%s, %s)', (student_id, password_hash.decode('utf-8')))
    cursor.execute('INSERT INTO student_xp (student_id, xp, level) VALUES (%s, 0, 1)', (student_id,))
    
    month_names = ['জানুয়ারি', 'ফেব্রুয়ারি', 'মার্চ', 'এপ্রিল', 'মে', 'জুন', 
                   'জুলাই', 'আগস্ট', 'সেপ্টেম্বর', 'অক্টোবর', 'নভেম্বর', 'ডিসেম্বর']
    for month in range(1, 13):
        cursor.execute('INSERT INTO fees_records (student_id, month, month_name, year, amount, status) VALUES (%s, %s, %s, %s, %s, %s)',
                      (student_id, month, month_names[month-1], 2026, 800, 'unpaid'))
    
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'student_id': student_id, 'password': password})

@app.route('/api/students/<student_id>', methods=['PUT'])
@admin_required
def update_student(student_id):
    data = request.get_json()
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE students 
        SET name = %s, class = %s, email = %s, contact = %s, address = %s, guardian_name = %s, guardian_phone = %s 
        WHERE student_id = %s
    ''', (data['name'], data['class'], data.get('email', ''), data.get('contact', ''),
          data.get('address', ''), data.get('guardian_name', ''), data.get('guardian_phone', ''), student_id))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/api/students/<student_id>', methods=['DELETE'])
@admin_required
def delete_student(student_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('UPDATE students SET is_deleted = 1 WHERE student_id = %s', (student_id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/api/students/<student_id>/reset-password', methods=['POST'])
@admin_required
def reset_student_password(student_id):
    data = request.get_json()
    new_password = data.get('new_password', '123456')
    password_hash = bcrypt.hashpw(new_password.encode('utf-8'), bcrypt.gensalt())
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('UPDATE student_credentials SET password_hash = %s WHERE student_id = %s', (password_hash.decode('utf-8'), student_id))
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'new_password': new_password})

@app.route('/api/students/search', methods=['GET'])
@admin_required
def search_students():
    query = request.args.get('q', '').strip()
    class_filter = request.args.get('class', '')
    conn = get_db()
    cursor = conn.cursor()
    
    sql = '''
        SELECT s.*, COALESCE(sx.xp, 0) as xp, COALESCE(sx.level, 1) as level
        FROM students s
        LEFT JOIN student_xp sx ON s.student_id = sx.student_id
        WHERE s.is_deleted = 0 AND (s.student_id LIKE %s OR s.name LIKE %s OR s.email LIKE %s)
    '''
    params = [f'%{query}%', f'%{query}%', f'%{query}%']
    if class_filter and class_filter != 'all':
        sql += ' AND s.class = %s'
        params.append(class_filter)
    sql += ' ORDER BY s.student_id'
    
    cursor.execute(sql, params)
    students = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify(students)

@app.route('/api/students/export-csv', methods=['GET'])
@admin_required
def export_students_csv():
    class_filter = request.args.get('class', '')
    conn = get_db()
    cursor = conn.cursor()
    
    sql = 'SELECT student_id, name, class, email, contact, address, guardian_name, guardian_phone, admission_year FROM students WHERE is_deleted = 0'
    params = []
    if class_filter and class_filter != 'all':
        sql += ' AND class = %s'
        params.append(class_filter)
    sql += ' ORDER BY student_id'
    
    cursor.execute(sql, params)
    students = cursor.fetchall()
    conn.close()
    
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Student ID', 'Name', 'Class', 'Email', 'Contact', 'Address', 'Guardian Name', 'Guardian Phone', 'Admission Year'])
    for student in students:
        writer.writerow([student['student_id'], student['name'], student['class'], 
                        student['email'], student['contact'], student['address'],
                        student['guardian_name'], student['guardian_phone'], student['admission_year']])
    
    output.seek(0)
    return send_file(io.BytesIO(output.getvalue().encode('utf-8-sig')),
                    mimetype='text/csv',
                    as_attachment=True,
                    download_name=f'students_export_{datetime.now().strftime("%Y%m%d")}.csv')

@app.route('/api/students/import-csv', methods=['POST'])
@admin_required
def import_students_csv():
    if 'file' not in request.files:
        return jsonify({'success': False, 'message': 'No file uploaded'})
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'success': False, 'message': 'No file selected'})
    
    if not file.filename.endswith('.csv'):
        return jsonify({'success': False, 'message': 'Please upload a CSV file'})
    
    try:
        stream = io.StringIO(file.stream.read().decode('utf-8-sig'))
        csv_reader = csv.reader(stream)
        headers = next(csv_reader)
        
        conn = get_db()
        cursor = conn.cursor()
        month_names = ['জানুয়ারি', 'ফেব্রুয়ারি', 'মার্চ', 'এপ্রিল', 'মে', 'জুন', 
                       'জুলাই', 'আগস্ট', 'সেপ্টেম্বর', 'অক্টোবর', 'নভেম্বর', 'ডিসেম্বর']
        
        imported = 0
        skipped = 0
        
        for row_num, row in enumerate(csv_reader, start=2):
            if len(row) < 2:
                skipped += 1
                continue
            
            name = row[0].strip() if len(row) > 0 else ''
            class_name = row[1].strip() if len(row) > 1 else ''
            email = row[2].strip() if len(row) > 2 else ''
            contact = row[3].strip() if len(row) > 3 else ''
            address = row[4].strip() if len(row) > 4 else ''
            guardian_name = row[5].strip() if len(row) > 5 else ''
            guardian_phone = row[6].strip() if len(row) > 6 else ''
            
            if not name or not class_name:
                skipped += 1
                continue
            
            student_id = generate_student_id(class_name)
            password = '123456'
            password_hash = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt())
            
            cursor.execute('''
                INSERT INTO students (student_id, name, class, email, contact, address, guardian_name, guardian_phone, admission_year) 
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ''', (student_id, name, class_name, email, contact, address, guardian_name, guardian_phone, 2026))
            cursor.execute('INSERT INTO student_credentials (student_id, password_hash) VALUES (%s, %s)', (student_id, password_hash.decode('utf-8')))
            cursor.execute('INSERT INTO student_xp (student_id, xp, level) VALUES (%s, 0, 1)', (student_id,))
            
            for month in range(1, 13):
                cursor.execute('INSERT INTO fees_records (student_id, month, month_name, year, amount, status) VALUES (%s, %s, %s, %s, %s, %s)',
                              (student_id, month, month_names[month-1], 2026, 800, 'unpaid'))
            
            imported += 1
        
        conn.commit()
        conn.close()
        return jsonify({'success': True, 'imported': imported, 'skipped': skipped})
        
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})

# ==================== FEES MANAGEMENT ====================
@app.route('/api/fees/students', methods=['GET'])
@admin_required
def get_fees_students():
    month = request.args.get('month')
    year = request.args.get('year', 2026)
    status = request.args.get('status', 'all')
    class_filter = request.args.get('class', '')
    
    conn = get_db()
    cursor = conn.cursor()
    
    query = '''
        SELECT s.student_id, s.name, s.class, s.email, s.contact, fr.month, fr.month_name, fr.year, fr.amount, fr.status, fr.paid_date, fr.remarks
        FROM students s
        JOIN fees_records fr ON s.student_id = fr.student_id
        WHERE fr.year = %s AND s.is_deleted = 0
    '''
    params = [year]
    if month and month != '':
        query += ' AND fr.month = %s'
        params.append(month)
    if status != 'all':
        query += ' AND fr.status = %s'
        params.append(status)
    if class_filter and class_filter != 'all':
        query += ' AND s.class = %s'
        params.append(class_filter)
    query += ' ORDER BY s.class, s.name, fr.month'
    
    cursor.execute(query, params)
    records = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify(records)

@app.route('/api/student/fees', methods=['GET'])
@login_required
def get_student_fees():
    conn = get_db()
    cursor = conn.cursor()
    
    if session.get('admin_id'):
        student_id = request.args.get('student_id')
        if not student_id:
            conn.close()
            return jsonify({'error': 'Student ID required'}), 400
    else:
        student_id = session['student_id']
    
    cursor.execute('''
        SELECT month, month_name, year, amount, status, 
               CASE WHEN paid_date IS NOT NULL THEN to_char(paid_date, 'YYYY-MM-DD') ELSE NULL END as paid_date, 
               remarks
        FROM fees_records
        WHERE student_id = %s
        ORDER BY year, month
    ''', (student_id,))
    records = [dict(row) for row in cursor.fetchall()]
    
    total_due = sum(r['amount'] for r in records if r['status'] == 'unpaid')
    total_paid = sum(r['amount'] for r in records if r['status'] == 'paid')
    
    cursor.execute('SELECT name, class FROM students WHERE student_id = %s', (student_id,))
    student = cursor.fetchone()
    
    conn.close()
    return jsonify({
        'records': records, 
        'total_due': total_due, 
        'total_paid': total_paid,
        'student_name': student['name'] if student else None,
        'student_class': student['class'] if student else None
    })

@app.route('/api/student/<student_id>/fee', methods=['POST'])
@admin_required
def update_student_fee(student_id):
    data = request.get_json()
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE fees_records 
        SET status = %s, amount = %s, paid_date = %s, remarks = %s
        WHERE student_id = %s AND month = %s AND year = %s
    ''', (data['status'], data.get('amount', 0), 
          datetime.now().isoformat() if data['status'] == 'paid' else None,
          data.get('remarks', ''), student_id, data['month'], data['year']))
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'message': 'ফি আপডেট হয়েছে'})

@app.route('/api/settings/default-fee', methods=['GET'])
def get_default_fee():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT value FROM settings WHERE key = %s', ('default_fee_amount',))
    result = cursor.fetchone()
    conn.close()
    return jsonify({'default_fee': int(result['value']) if result else 800})

@app.route('/api/settings/default-fee', methods=['POST'])
@admin_required
def set_default_fee():
    data = request.get_json()
    amount = data.get('amount', 800)
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('UPDATE settings SET value = %s WHERE key = %s', (str(amount), 'default_fee_amount'))
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'default_fee': amount})

@app.route('/api/fees/report', methods=['GET'])
@admin_required
def generate_fees_report():
    month = request.args.get('month')
    year = request.args.get('year', 2026)
    status = request.args.get('status', 'all')
    class_filter = request.args.get('class', '')
    
    conn = get_db()
    cursor = conn.cursor()
    
    if month and month != '':
        query = '''
            SELECT s.student_id, s.name, s.class, s.email, fr.amount, fr.status, fr.paid_date, fr.remarks
            FROM students s
            JOIN fees_records fr ON s.student_id = fr.student_id
            WHERE fr.month = %s AND fr.year = %s AND s.is_deleted = 0
        '''
        params = [month, year]
        if status != 'all':
            query += ' AND fr.status = %s'
            params.append(status)
        if class_filter and class_filter != 'all':
            query += ' AND s.class = %s'
            params.append(class_filter)
        query += ' ORDER BY s.class, s.name'
        cursor.execute(query, params)
    else:
        query = '''
            SELECT s.student_id, s.name, s.class, s.email, 
                   SUM(CASE WHEN fr.status = 'paid' THEN fr.amount ELSE 0 END) as paid_amount,
                   SUM(CASE WHEN fr.status = 'unpaid' THEN fr.amount ELSE 0 END) as due_amount
            FROM students s
            LEFT JOIN fees_records fr ON s.student_id = fr.student_id AND fr.year = %s
            WHERE s.is_deleted = 0
        '''
        params = [year]
        if status == 'paid':
            query += ' AND fr.status = \'paid\''
        elif status == 'unpaid':
            query += ' AND (fr.status = \'unpaid\' OR fr.status IS NULL)'
        if class_filter and class_filter != 'all':
            query += ' AND s.class = %s'
            params.append(class_filter)
        query += ' GROUP BY s.student_id ORDER BY s.class, s.name'
        cursor.execute(query, params)
    
    records = [dict(row) for row in cursor.fetchall()]
    conn.close()
    
    df = pd.DataFrame(records)
    output = BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, sheet_name=f'Fees_Report_{year}', index=False)
    output.seek(0)
    
    return send_file(output, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    as_attachment=True, download_name=f'fees_report_{year}_{month}.xlsx')

# ==================== EXAMS MANAGEMENT ====================
@app.route('/api/exams', methods=['GET'])
@login_required
def get_exams():
    conn = get_db()
    cursor = conn.cursor()
    if session.get('admin_id'):
        cursor.execute('SELECT * FROM exams ORDER BY created_at DESC')
    else:
        cursor.execute('''
            SELECT e.*, (SELECT COUNT(*) FROM exam_attempts WHERE exam_id = e.exam_id AND student_id = %s) as attempts_made 
            FROM exams e 
            WHERE (e.class_name IS NULL OR e.class_name = %s) 
            ORDER BY e.start_date
        ''', (session['student_id'], session.get('student_class')))
    exams = [dict(row) for row in cursor.fetchall()]
    for exam in exams:
        cursor.execute('SELECT COUNT(*) as count FROM questions WHERE exam_id = %s', (exam['exam_id'],))
        exam['question_count'] = cursor.fetchone()['count'] or 0
    conn.close()
    return jsonify(exams)

@app.route('/api/exams', methods=['POST'])
@admin_required
def create_exam():
    data = request.get_json()
    exam_id = f'EXM{random.randint(1000, 9999)}'
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO exams (exam_id, title, description, class_name, time_limit_minutes, total_marks, passing_marks, start_date, end_date, max_attempts) 
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    ''', (exam_id, data['title'], data.get('description', ''), data.get('class_name'), 
          data['time_limit'], data['total_marks'], data['passing_marks'], 
          data['start_date'], data['end_date'], data.get('max_attempts', 1)))
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'exam_id': exam_id})

@app.route('/api/exams/<exam_id>', methods=['PUT'])
@admin_required
def update_exam(exam_id):
    data = request.get_json()
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE exams 
        SET title = %s, description = %s, class_name = %s, time_limit_minutes = %s, total_marks = %s, passing_marks = %s, start_date = %s, end_date = %s, max_attempts = %s
        WHERE exam_id = %s
    ''', (data['title'], data.get('description', ''), data.get('class_name'), 
          data['time_limit'], data['total_marks'], data['passing_marks'], 
          data['start_date'], data['end_date'], data.get('max_attempts', 1), exam_id))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/api/exams/<exam_id>', methods=['DELETE'])
@admin_required
def delete_exam(exam_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM questions WHERE exam_id = %s', (exam_id,))
    cursor.execute('DELETE FROM exams WHERE exam_id = %s', (exam_id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/api/exams/<exam_id>/questions', methods=['GET'])
@login_required
def get_questions(exam_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM questions WHERE exam_id = %s ORDER BY question_id', (exam_id,))
    questions = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify(questions)

@app.route('/api/exams/<exam_id>/questions', methods=['POST'])
@admin_required
def add_question(exam_id):
    data = request.get_json()
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO questions (exam_id, question_text, option_a, option_b, option_c, option_d, correct_answer, marks) 
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    ''', (exam_id, data['question_text'], data['option_a'], data['option_b'], 
          data['option_c'], data['option_d'], data['correct_answer'], data.get('marks', 1)))
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'question_id': cursor.lastrowid})

@app.route('/api/exams/questions/<int:question_id>', methods=['PUT'])
@admin_required
def update_question(question_id):
    data = request.get_json()
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE questions 
        SET question_text = %s, option_a = %s, option_b = %s, option_c = %s, option_d = %s, correct_answer = %s, marks = %s
        WHERE question_id = %s
    ''', (data['question_text'], data['option_a'], data['option_b'], 
          data['option_c'], data['option_d'], data['correct_answer'], data.get('marks', 1), question_id))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/api/exams/questions/<int:question_id>', methods=['DELETE'])
@admin_required
def delete_question(question_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM questions WHERE question_id = %s', (question_id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/api/exams/<exam_id>/start', methods=['POST'])
@login_required
def start_exam(exam_id):
    if session.get('admin_id'):
        return jsonify({'success': False, 'message': 'Admins cannot take exams'})
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM exams WHERE exam_id = %s', (exam_id,))
    exam = cursor.fetchone()
    if not exam:
        conn.close()
        return jsonify({'success': False, 'message': 'Exam not found'})
    
    cursor.execute('SELECT COUNT(*) as count FROM exam_attempts WHERE exam_id = %s AND student_id = %s', (exam_id, session['student_id']))
    if cursor.fetchone()['count'] >= exam['max_attempts']:
        conn.close()
        return jsonify({'success': False, 'message': 'সর্বোচ্চ চেষ্টা হয়ে গেছে'})
    
    now = datetime.now()
    start_date = exam['start_date']
    end_date = exam['end_date']
    if now < start_date:
        conn.close()
        return jsonify({'success': False, 'message': 'পরীক্ষা এখনো শুরু হয়নি'})
    if now > end_date:
        conn.close()
        return jsonify({'success': False, 'message': 'পরীক্ষার সময় শেষ হয়েছে'})
    
    cursor.execute('SELECT * FROM questions WHERE exam_id = %s', (exam_id,))
    questions = [dict(q) for q in cursor.fetchall()]
    if not questions:
        conn.close()
        return jsonify({'success': False, 'message': 'এই পরীক্ষায় কোনো প্রশ্ন নেই'})
    
    conn.close()
    return jsonify({'success': True, 'exam': dict(exam), 'questions': questions, 'time_limit': exam['time_limit_minutes'] * 60})

@app.route('/api/exams/submit', methods=['POST'])
@login_required
def submit_exam():
    if session.get('admin_id'):
        return jsonify({'success': False, 'message': 'Admins cannot submit exams'})
    
    data = request.get_json()
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM exams WHERE exam_id = %s', (data['exam_id'],))
    exam = cursor.fetchone()
    cursor.execute('SELECT * FROM questions WHERE exam_id = %s', (data['exam_id'],))
    questions = [dict(q) for q in cursor.fetchall()]
    
    score = 0
    for i, q in enumerate(questions):
        if data['answers'].get(str(i + 1)) == q['correct_answer']:
            score += q['marks']
    
    max_score = sum(q['marks'] for q in questions)
    percentage = (score / max_score * 100) if max_score > 0 else 0
    passed = percentage >= exam['passing_marks']
    
    cursor.execute('''
        INSERT INTO exam_attempts (student_id, exam_id, score, percentage, passed, answers, time_taken_seconds, started_at) 
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    ''', (session['student_id'], data['exam_id'], score, percentage, 1 if passed else 0, 
          json.dumps(data['answers']), data['time_taken'], (datetime.now() - timedelta(seconds=data['time_taken'])).isoformat()))
    
    xp_earned = 50 + int(percentage / 2)
    if percentage == 100:
        xp_earned += 100
        cursor.execute('INSERT INTO student_badges (student_id, badge_id) VALUES (%s, %s) ON CONFLICT DO NOTHING', (session['student_id'], 'perfect_score'))
    
    cursor.execute('SELECT xp, level FROM student_xp WHERE student_id = %s', (session['student_id'],))
    xp_data = cursor.fetchone()
    if xp_data:
        new_xp = xp_data['xp'] + xp_earned
        new_level = min(new_xp // 100 + 1, 20)
        cursor.execute('UPDATE student_xp SET xp = %s, level = %s WHERE student_id = %s', (new_xp, new_level, session['student_id']))
    else:
        cursor.execute('INSERT INTO student_xp (student_id, xp, level) VALUES (%s, %s, %s)', (session['student_id'], xp_earned, 1))
    
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'score': score, 'max_score': max_score, 
                    'percentage': round(percentage, 2), 'passed': passed, 'xp_earned': xp_earned})

@app.route('/api/results/download/<exam_id>', methods=['GET'])
@admin_required
def download_exam_results(exam_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT s.student_id, s.name, s.class, s.email, ea.percentage, ea.score, ea.passed, ea.submitted_at
        FROM exam_attempts ea
        JOIN students s ON ea.student_id = s.student_id
        WHERE ea.exam_id = %s
        ORDER BY ea.percentage DESC
    ''', (exam_id,))
    results = [dict(row) for row in cursor.fetchall()]
    cursor.execute('SELECT title FROM exams WHERE exam_id = %s', (exam_id,))
    exam = cursor.fetchone()
    conn.close()
    
    df = pd.DataFrame(results)
    output = BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, sheet_name='Exam Results', index=False)
    output.seek(0)
    return send_file(output, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    as_attachment=True, download_name=f'{exam["title"]}_results.xlsx')

@app.route('/api/student/exam/<exam_id>/answers', methods=['GET'])
@login_required
def get_student_exam_answers(exam_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT * FROM exam_attempts WHERE student_id = %s AND exam_id = %s
        ORDER BY submitted_at DESC LIMIT 1
    ''', (session['student_id'], exam_id))
    attempt = cursor.fetchone()
    if not attempt:
        conn.close()
        return jsonify({'error': 'No attempt found'}), 404
    cursor.execute('SELECT * FROM exams WHERE exam_id = %s', (exam_id,))
    exam = cursor.fetchone()
    cursor.execute('SELECT * FROM questions WHERE exam_id = %s', (exam_id,))
    questions = [dict(q) for q in cursor.fetchall()]
    conn.close()
    return jsonify({
        'attempt': dict(attempt), 'exam': dict(exam), 'questions': questions,
        'answers': json.loads(attempt['answers']) if attempt['answers'] else {}
    })

# ==================== STATS ====================
@app.route('/api/stats', methods=['GET'])
@login_required
def get_stats():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT COUNT(*) as count FROM students WHERE is_deleted = 0')
    total_students = cursor.fetchone()['count'] or 0
    cursor.execute('SELECT COUNT(*) as count FROM exams')
    total_exams = cursor.fetchone()['count'] or 0
    cursor.execute('SELECT AVG(percentage) as avg FROM exam_attempts')
    avg_score = cursor.fetchone()['avg'] or 0
    cursor.execute('SELECT COUNT(*) as passed FROM exam_attempts WHERE passed = 1')
    passed_count = cursor.fetchone()['passed'] or 0
    cursor.execute('SELECT COUNT(*) as total FROM exam_attempts')
    total_attempts = cursor.fetchone()['total'] or 0
    pass_rate = (passed_count / total_attempts * 100) if total_attempts > 0 else 0
    
    stats = {'total_students': total_students, 'total_exams': total_exams, 
             'average_score': round(avg_score, 2), 'pass_rate': round(pass_rate, 2)}
    
    if session.get('student_id'):
        cursor.execute('SELECT COUNT(*) as count FROM exam_attempts WHERE student_id = %s', (session['student_id'],))
        stats['my_exams_taken'] = cursor.fetchone()['count'] or 0
        cursor.execute('SELECT COUNT(*) as count FROM exam_attempts WHERE student_id = %s AND passed = 1', (session['student_id'],))
        stats['my_passed'] = cursor.fetchone()['count'] or 0
        cursor.execute('SELECT AVG(percentage) as avg FROM exam_attempts WHERE student_id = %s', (session['student_id'],))
        stats['my_avg_score'] = round(cursor.fetchone()['avg'] or 0, 2)
        cursor.execute('SELECT level FROM student_xp WHERE student_id = %s', (session['student_id'],))
        xp = cursor.fetchone()
        stats['my_level'] = xp['level'] if xp else 1
    
    conn.close()
    return jsonify(stats)

@app.route('/api/leaderboard', methods=['GET'])
@login_required
def get_leaderboard():
    exam_id = request.args.get('exam')
    class_filter = request.args.get('class')
    limit = int(request.args.get('limit', 50))
    
    conn = get_db()
    cursor = conn.cursor()
    if exam_id:
        cursor.execute('''
            SELECT s.name, s.class, ea.percentage, ea.score
            FROM exam_attempts ea
            JOIN students s ON ea.student_id = s.student_id
            WHERE ea.exam_id = %s AND s.is_deleted = 0
            ORDER BY ea.percentage DESC LIMIT %s
        ''', (exam_id, limit))
        results = [dict(row) for row in cursor.fetchall()]
    else:
        cursor.execute('''
            SELECT s.name, s.class, COALESCE(sx.xp, 0) as xp, COALESCE(sx.level, 1) as level
            FROM students s LEFT JOIN student_xp sx ON s.student_id = sx.student_id 
            WHERE s.is_deleted = 0 ORDER BY sx.xp DESC LIMIT %s
        ''', (limit,))
        results = [dict(row) for row in cursor.fetchall()]
    if class_filter:
        results = [r for r in results if str(r.get('class')) == str(class_filter)]
    conn.close()
    return jsonify(results)

@app.route('/api/badges', methods=['GET'])
@login_required
def get_badges():
    if session.get('admin_id'):
        return jsonify([])
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT b.badge_id, b.name, b.description, b.icon, sb.earned_at
        FROM badges b JOIN student_badges sb ON b.badge_id = sb.badge_id
        WHERE sb.student_id = %s ORDER BY sb.earned_at DESC
    ''', (session['student_id'],))
    badges = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify(badges)

# ==================== NOTIFICATIONS ====================
@app.route('/api/notifications', methods=['GET'])
@login_required
def get_notifications():
    if session.get('admin_id'):
        return jsonify([])
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM notifications WHERE student_id = %s ORDER BY created_at DESC LIMIT 50', (session['student_id'],))
    notifs = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify(notifs)

@app.route('/api/notifications/mark-read', methods=['POST'])
@login_required
def mark_notifications_read():
    if session.get('admin_id'):
        return jsonify({'success': True})
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('UPDATE notifications SET is_read = 1 WHERE student_id = %s', (session['student_id'],))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/api/notifications/download/<filename>')
@login_required
def download_notification_file(filename):
    # For Supabase, generate signed URL or return public URL
    try:
        public_url = supabase.storage.from_('uploads').get_public_url(f"uploads/{filename}")
        return redirect(public_url)
    except:
        return jsonify({'error': 'File not found'}), 404

@app.route('/api/broadcast', methods=['POST'])
@admin_required
def broadcast_message():
    data = request.get_json()
    message = data.get('message')
    target = data.get('target')
    file_url = data.get('file_url')
    file_name = data.get('file_name')
    
    conn = get_db()
    cursor = conn.cursor()
    if target == 'all':
        cursor.execute('SELECT student_id FROM students WHERE is_deleted = 0')
        students = cursor.fetchall()
    elif target.startswith('class_'):
        class_name = target.replace('class_', '')
        cursor.execute('SELECT student_id FROM students WHERE class = %s AND is_deleted = 0', (class_name,))
        students = cursor.fetchall()
    else:
        students = []
    
    for student in students:
        cursor.execute('''
            INSERT INTO notifications (student_id, message, file_url, file_name, is_read, created_at) 
            VALUES (%s, %s, %s, %s, %s, %s)
        ''', (student['student_id'], message, file_url, file_name, 0, datetime.now().isoformat()))
    
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'count': len(students)})

@app.route('/api/upload', methods=['POST'])
@admin_required
def upload_file():
    if 'file' not in request.files:
        return jsonify({'success': False, 'message': 'No file'})
    file = request.files['file']
    if file.filename == '':
        return jsonify({'success': False, 'message': 'No file selected'})
    if file and allowed_file(file.filename):
        filename = secure_filename(f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{file.filename}")
        file_path = f"uploads/{filename}"
        
        # Upload to Supabase Storage
        public_url = upload_to_supabase(file, 'uploads', file_path)
        
        if public_url:
            return jsonify({'success': True, 'url': public_url, 'filename': filename})
    return jsonify({'success': False, 'message': 'File type not allowed'})

# ==================== CONTACT ====================
@app.route('/api/contact', methods=['POST'])
def submit_contact():
    data = request.get_json()
    name = data.get('name', '').strip()
    email = data.get('email', '').strip()
    phone = data.get('phone', '').strip()
    message = data.get('message', '').strip()
    if not name or not email or not phone or not message:
        return jsonify({'success': False, 'message': 'সকল তথ্য পূরণ করুন'})
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('INSERT INTO contact_messages (name, email, phone, message) VALUES (%s, %s, %s, %s)', (name, email, phone, message))
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'message': 'আপনার বার্তা পাঠানো হয়েছে। শীঘ্রই যোগাযোগ করা হবে।'})

@app.route('/api/admin/messages', methods=['GET'])
@admin_required
def get_messages():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM contact_messages ORDER BY created_at DESC')
    messages = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify(messages)

@app.route('/api/admin/messages/<int:msg_id>/read', methods=['PUT'])
@admin_required
def mark_message_read(msg_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('UPDATE contact_messages SET status = %s WHERE id = %s', ('read', msg_id))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/api/admin/messages/<int:msg_id>', methods=['DELETE'])
@admin_required
def delete_message(msg_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM contact_messages WHERE id = %s', (msg_id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

# ==================== CLASS SCHEDULE ====================
@app.route('/api/schedule', methods=['GET'])
def get_schedule():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM class_schedule WHERE is_active = 1 ORDER BY CAST(class_name AS INTEGER), id')
    schedules = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify(schedules)

@app.route('/api/schedule/year/<year>', methods=['GET'])
def get_schedule_by_year(year):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM class_schedule WHERE is_active = 1 AND academic_year = %s ORDER BY CAST(class_name AS INTEGER), id', (year,))
    schedules = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify(schedules)

@app.route('/api/admin/schedule', methods=['GET'])
@admin_required
def get_admin_schedule():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM class_schedule ORDER BY CAST(class_name AS INTEGER), id')
    schedules = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify(schedules)

@app.route('/api/admin/schedule', methods=['POST'])
@admin_required
def add_schedule():
    data = request.get_json()
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO class_schedule (class_name, days, time_slot, subject, teacher, academic_year)
        VALUES (%s, %s, %s, %s, %s, %s)
    ''', (data['class_name'], data['days'], data['time_slot'], data['subject'], data['teacher'], data.get('academic_year', '2025')))
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'id': cursor.lastrowid})

@app.route('/api/admin/schedule/<int:schedule_id>', methods=['PUT'])
@admin_required
def update_schedule(schedule_id):
    data = request.get_json()
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE class_schedule 
        SET days = %s, time_slot = %s, subject = %s, teacher = %s, academic_year = %s
        WHERE id = %s
    ''', (data['days'], data['time_slot'], data['subject'], data['teacher'], data.get('academic_year', '2025'), schedule_id))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/api/admin/schedule/<int:schedule_id>', methods=['DELETE'])
@admin_required
def delete_schedule(schedule_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM class_schedule WHERE id = %s', (schedule_id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

# ==================== ACADEMIC YEAR SETTINGS ====================
@app.route('/api/settings/academic-year', methods=['GET'])
def get_academic_year():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT value FROM settings WHERE key = %s', ('academic_year',))
    result = cursor.fetchone()
    conn.close()
    return jsonify({'academic_year': result['value'] if result else '2025'})

@app.route('/api/settings/academic-year', methods=['POST'])
@admin_required
def set_academic_year():
    data = request.get_json()
    year = data.get('academic_year', '2025')
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('UPDATE settings SET value = %s WHERE key = %s', (year, 'academic_year'))
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'academic_year': year})

# ==================== SERVE STATIC FILES ====================
@app.route('/static/<path:filename>')
def serve_static(filename):
    return send_file(os.path.join('static', filename))

# ==================== MAIN ====================
if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    debug = os.environ.get('FLASK_DEBUG', 'False').lower() == 'true'
    
    print("=" * 60)
    print("  🧪 Home of Chemistry - Complete Education System")
    print("=" * 60)
    print("\n✅ Server Started!")
    print(f"📍 URL: http://localhost:{port}")
    print("\n🔐 Login Credentials:")
    print("   Admin: username='admin', password='admin123'")
    print("   Student: ID='90001', password='123456'")
    print("\n💾 Database: Supabase PostgreSQL")
    print("=" * 60)
    
    app.run(host='0.0.0.0', port=port, debug=debug)