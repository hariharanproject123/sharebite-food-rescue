import base64
import os
import re
import json
import uuid
import random
import sqlite3
import urllib.request
import urllib.parse
from datetime import datetime
from flask import Flask, render_template, request, jsonify
from PIL import Image
from google import genai
from google.genai import types

app = Flask(__name__)
app.config['UPLOAD_FOLDER'] = 'static/uploads'
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

DB_PATH = 'sharebite.db'
client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))

# Real SMS OTP-kku Fast2SMS API Key inga podunga (https://www.fast2sms.com)
FAST2SMS_API_KEY = os.environ.get("FAST2SMS_API_KEY", "")

otp_store = {}
verified_phones = set()

LANG_NAMES = {
    "en": "English", "ta": "Tamil", "ml": "Malayalam", "hi": "Hindi", "kn": "Kannada",
    "te": "Telugu", "bn": "Bengali", "mr": "Marathi", "gu": "Gujarati", "pa": "Punjabi",
    "or": "Odia", "ur": "Urdu", "es": "Spanish", "fr": "French", "de": "German",
    "ar": "Arabic", "ja": "Japanese", "ko": "Korean", "zh": "Chinese (Simplified)",
    "pt": "Portuguese", "ru": "Russian", "it": "Italian", "id": "Indonesian",
    "tr": "Turkish", "vi": "Vietnamese", "th": "Thai"
}

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS donations (
        id TEXT PRIMARY KEY,
        food_item TEXT,
        servings INTEGER,
        food_type TEXT DEFAULT 'Veg',
        best_before_hours INTEGER DEFAULT 4,
        donor_name TEXT,
        address TEXT,
        contact TEXT,
        image_url TEXT,
        claimed_by TEXT,
        picked_up_by TEXT,
        pickup_time TEXT,
        created_at TEXT
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS volunteers (
        id TEXT PRIMARY KEY,
        name TEXT,
        address TEXT,
        contact TEXT,
        date TEXT
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS charities (
        id TEXT PRIMARY KEY,
        name TEXT,
        reg_no TEXT UNIQUE,
        address TEXT,
        contact TEXT,
        capacity TEXT,
        status TEXT
    )''')
    # Seed sample data once
    if c.execute('SELECT COUNT(*) FROM donations').fetchone()[0] == 0:
        c.execute('''INSERT INTO donations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''', (
            "DON-101", "Vegetable Biryani & Raita (Catering Tray)", 25, "Veg", 4,
            "Green Leaf Events", "124 MG Road, Indiranagar", "9876543210",
            "https://images.unsplash.com/photo-1563379091339-03b21ab4a4f8?auto=format&fit=crop&w=600&q=80",
            None, None, None, datetime.now().strftime("%d %b %Y, %I:%M %p")
        ))
    if c.execute('SELECT COUNT(*) FROM charities').fetchone()[0] == 0:
        c.execute('''INSERT INTO charities VALUES (?,?,?,?,?,?,?)''', (
            "ORG-1001", "Hope Care Foundation", "TN/TRUST/2020/1045",
            "Anna Nagar, Chennai", "9840012345", "120", "Verified Original"
        ))
    conn.commit()
    conn.close()

init_db()

def send_real_sms(phone, otp_code):
    if not FAST2SMS_API_KEY:
        return False, "demo"
    try:
        url = "https://www.fast2sms.com/dev/bulkV2"
        params = urllib.parse.urlencode({
            "authorization": FAST2SMS_API_KEY,
            "variables_values": otp_code,
            "route": "otp",
            "numbers": phone
        })
        req = urllib.request.Request(f"{url}?{params}")
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode())
            if data.get("return"):
                return True, "sms_sent"
            return False, str(data.get("message", "SMS failed"))
    except Exception as e:
        return False, str(e)

@app.route('/')
def home():
    conn = get_db()
    donations = [dict(r) for r in conn.execute('SELECT * FROM donations ORDER BY rowid DESC').fetchall()]
    volunteers = [dict(r) for r in conn.execute('SELECT * FROM volunteers ORDER BY rowid DESC').fetchall()]
    charities = [dict(r) for r in conn.execute('SELECT * FROM charities ORDER BY rowid DESC').fetchall()]
    conn.close()

    total_meals = sum(d['servings'] for d in donations)
    co2_saved = round(total_meals * 2.5, 1)
    return render_template(
        'index.html',
        donations=donations,
        volunteers=volunteers,
        charities=charities,
        stats={
            "meals": total_meals,
            "co2": co2_saved,
            "volunteers": len(volunteers),
            "charities": len(charities)
        }
    )

@app.route('/api/impact')
def api_impact():
    conn = get_db()
    donations = [dict(r) for r in conn.execute('SELECT servings, picked_up_by FROM donations').fetchall()]
    vols = conn.execute('SELECT COUNT(*) FROM volunteers').fetchone()[0]
    orgs = conn.execute('SELECT COUNT(*) FROM charities').fetchone()[0]
    conn.close()
    total_meals = sum(d['servings'] for d in donations)
    completed = sum(1 for d in donations if d['picked_up_by'])
    return jsonify({
        "total_meals_listed": total_meals,
        "completed_pickups": completed,
        "co2_saved_kg": round(total_meals * 2.5, 1),
        "verified_volunteers": vols,
        "verified_charities": orgs
    })

@app.route('/send-otp', methods=['POST'])
def send_otp():
    data = request.json
    phone = ''.join(filter(str.isdigit, str(data.get('phone', ''))))
    if len(phone) < 10:
        return jsonify({'error': 'Enter a valid 10-digit mobile number'}), 400
    phone = phone[-10:]
    otp_code = str(random.randint(100000, 999999))
    otp_store[phone] = otp_code

    sent, mode = send_real_sms(phone, otp_code)
    if sent:
        return jsonify({'status': 'success', 'message': f'OTP sent to +91 {phone} via SMS', 'mode': 'sms'})
    return jsonify({
        'status': 'success',
        'message': f'Demo Mode (Fast2SMS key not set): OTP for {phone} is {otp_code}',
        'demo_otp': otp_code,
        'mode': 'demo'
    })

@app.route('/verify-otp', methods=['POST'])
def verify_otp():
    data = request.json
    phone = ''.join(filter(str.isdigit, str(data.get('phone', ''))))[-10:]
    entered = str(data.get('otp', '')).strip()
    if phone in otp_store and otp_store[phone] == entered:
        verified_phones.add(phone)
        del otp_store[phone]
        return jsonify({'status': 'verified', 'phone': phone})
    return jsonify({'error': 'Invalid OTP. Please check and try again.'}), 400

@app.route('/check-trust-code', methods=['POST'])
def check_trust_code():
    data = request.json
    code = str(data.get('reg_no', '')).strip().upper()
    if not code:
        return jsonify({'status': 'invalid', 'message': 'Please enter a Trust Code.'}), 400
    conn = get_db()
    exists = conn.execute('SELECT 1 FROM charities WHERE reg_no = ?', (code,)).fetchone()
    conn.close()
    if exists:
        return jsonify({'status': 'duplicate', 'message': f'Duplicate Trust! Code "{code}" is already registered.'})
    if len(code) < 6 or not re.match(r'^[A-Z0-9/\-]{6,30}$', code) or not any(c.isdigit() for c in code):
        return jsonify({'status': 'suspicious', 'message': f'Invalid / Suspicious Code "{code}". Example: TN/TRUST/2024/1234.'})
    return jsonify({'status': 'original', 'message': f'Original Trust Code Verified! "{code}" is unique and valid.'})

@app.route('/translate-ui', methods=['POST'])
def translate_ui():
    data = request.json
    lang_code = data.get('lang', 'en')
    target_lang = LANG_NAMES.get(lang_code, 'English')
    strings = data.get('strings', {})
    if lang_code == 'en':
        return jsonify(strings)
    try:
        prompt = f"Translate the values of this JSON object into {target_lang}. Keep keys unchanged. Return valid JSON only.\n{json.dumps(strings, ensure_ascii=False)}"
        response = client.models.generate_content(
            model='gemini-3.5-flash-lite',
            contents=prompt,
            config=types.GenerateContentConfig(response_mime_type="application/json")
        )
        translated = json.loads(response.text)
        if isinstance(translated, list):
            translated = translated[0]
        return jsonify(translated)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/analyze-food', methods=['POST'])
def analyze_food():
    if 'food_image' not in request.files:
        return jsonify({'error': 'No image uploaded'}), 400
    file = request.files['food_image']
    lang_code = request.form.get('lang', 'en')
    target_lang = LANG_NAMES.get(lang_code, 'English')
    if file.filename == '':
        return jsonify({'error': 'No selected file'}), 400
    filepath = os.path.join(app.config['UPLOAD_FOLDER'], file.filename)
    file.save(filepath)
    try:
        img = Image.open(filepath)
        prompt = f"Analyze this surplus food image. 1. Identify food ({target_lang}). 2. Estimate how many members it feeds (integer). 3. Freshness note ({target_lang})."
        response = client.models.generate_content(
            model='gemini-3.5-flash-lite',
            contents=[img, prompt],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema={
                    "type": "OBJECT",
                    "properties": {
                        "food_item": {"type": "STRING"},
                        "servings": {"type": "INTEGER"},
                        "notes": {"type": "STRING"}
                    },
                    "required": ["food_item", "servings", "notes"]
                }
            )
        )
        result = json.loads(response.text)
        if isinstance(result, list):
            result = result[0]
        result['image_url'] = f"/{filepath}".replace("\\", "/")
        return jsonify(result)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/analyze-waste', methods=['POST'])
def analyze_waste():
    if 'waste_image' not in request.files:
        return jsonify({'error': 'No image uploaded'}), 400
    file = request.files['waste_image']
    lang_code = request.form.get('lang', 'en')
    target_lang = LANG_NAMES.get(lang_code, 'English')
    if file.filename == '':
        return jsonify({'error': 'No selected file'}), 400
    filepath = os.path.join(app.config['UPLOAD_FOLDER'], "waste_" + file.filename)
    file.save(filepath)
    try:
        img = Image.open(filepath)
        prompt = f"Identify this wasted/spoiled food ({target_lang}), best recycling method ({target_lang}), and step-by-step instructions ({target_lang})."
        response = client.models.generate_content(
            model='gemini-3.5-flash-lite',
            contents=[img, prompt],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema={
                    "type": "OBJECT",
                    "properties": {
                        "waste_item": {"type": "STRING"},
                        "method": {"type": "STRING"},
                        "steps": {"type": "ARRAY", "items": {"type": "STRING"}}
                    },
                    "required": ["waste_item", "method", "steps"]
                }
            )
        )
        result = json.loads(response.text)
        if isinstance(result, list):
            result = result[0]
        return jsonify(result)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/submit-donation', methods=['POST'])
def submit_donation():
    data = request.json
    phone = ''.join(filter(str.isdigit, str(data.get('contact', ''))))[-10:]
    if phone not in verified_phones:
        return jsonify({'error': 'Please verify your mobile number with OTP first!'}), 400
    don_id = f"DON-{str(uuid.uuid4())[:4].upper()}"
    conn = get_db()
    conn.execute('''INSERT INTO donations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''', (
        don_id, data.get('food_item'), int(data.get('servings', 1)),
        data.get('food_type', 'Veg'), int(data.get('best_before_hours', 4)),
        data.get('donor_name'), data.get('address'), phone,
        data.get('image_url'), None, None, None,
        datetime.now().strftime("%d %b %Y, %I:%M %p")
    ))
    conn.commit()
    conn.close()
    return jsonify({'status': 'success', 'id': don_id})

@app.route('/register-volunteer', methods=['POST'])
def register_volunteer():
    data = request.json
    phone = ''.join(filter(str.isdigit, str(data.get('contact', ''))))[-10:]
    if phone not in verified_phones:
        return jsonify({'error': 'Please verify volunteer mobile number with OTP first!'}), 400
    vol_id = f"VOL-{datetime.now().strftime('%Y')}-{str(uuid.uuid4())[:5].upper()}"
    date_str = datetime.now().strftime("%d %B %Y")
    conn = get_db()
    conn.execute('INSERT INTO volunteers VALUES (?,?,?,?,?)', (
        vol_id, data.get('name'), data.get('address'), phone, date_str
    ))
    conn.commit()
    conn.close()
    return jsonify({'status': 'success', 'volunteer': {
        "id": vol_id, "name": data.get('name'), "address": data.get('address'),
        "contact": phone, "date": date_str
    }})

@app.route('/register-charity', methods=['POST'])
def register_charity():
    data = request.json
    reg_no = str(data.get('reg_no', '')).strip().upper()
    if len(reg_no) < 6 or not re.match(r'^[A-Z0-9/\-]{6,30}$', reg_no) or not any(c.isdigit() for c in reg_no):
        return jsonify({'error': 'Invalid Trust Code format.'}), 400
    conn = get_db()
    if conn.execute('SELECT 1 FROM charities WHERE reg_no = ?', (reg_no,)).fetchone():
        conn.close()
        return jsonify({'error': f'Duplicate Trust! Code "{reg_no}" is already registered.'}), 400
    org_id = f"ORG-{str(uuid.uuid4())[:4].upper()}"
    conn.execute('INSERT INTO charities VALUES (?,?,?,?,?,?,?)', (
        org_id, data.get('name'), reg_no, data.get('address'),
        data.get('contact'), str(data.get('capacity', '0')), "Verified Original"
    ))
    conn.commit()
    conn.close()
    return jsonify({'status': 'success', 'id': org_id})

@app.route('/claim-food', methods=['POST'])
def claim_food():
    data = request.json
    phone = ''.join(filter(str.isdigit, str(data.get('phone', ''))))[-10:]
    if phone not in verified_phones:
        return jsonify({'error': 'Please verify your mobile number with OTP first!'}), 400
    conn = get_db()
    conn.execute('UPDATE donations SET claimed_by = ? WHERE id = ?', (
        f"{data.get('charity_name')} ({phone})", data.get('donation_id')
    ))
    conn.commit()
    conn.close()
    return jsonify({'status': 'success'})

@app.route('/confirm-pickup', methods=['POST'])
def confirm_pickup():
    data = request.json
    phone = ''.join(filter(str.isdigit, str(data.get('phone', ''))))[-10:]
    if phone not in verified_phones:
        return jsonify({'error': 'Please verify your mobile number with OTP first!'}), 400
    conn = get_db()
    conn.execute('UPDATE donations SET picked_up_by = ?, pickup_time = ? WHERE id = ?', (
        f"{data.get('volunteer_name')} ({phone})",
        datetime.now().strftime("%I:%M %p, %d %b %Y"),
        data.get('donation_id')
    ))
    conn.commit()
    conn.close()
    return jsonify({'status': 'success'})

if __name__ == '__main__':
    app.run(debug=True, port=5000)




