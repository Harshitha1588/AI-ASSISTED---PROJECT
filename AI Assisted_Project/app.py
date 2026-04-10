from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3, os, re
from datetime import datetime, timedelta
from functools import wraps

app = Flask(__name__)
app.secret_key = os.environ.get('LIFELINK_SECRET_KEY', 'lifelink_secret_2024_xK9mP')
DATABASE = os.path.join(os.path.dirname(__file__), 'lifelink.db')

COMPATIBLE = {
    'A+':  ['A+','A-','O+','O-'],
    'A-':  ['A-','O-'],
    'B+':  ['B+','B-','O+','O-'],
    'B-':  ['B-','O-'],
    'AB+': ['A+','A-','B+','B-','AB+','AB-','O+','O-'],
    'AB-': ['A-','B-','AB-','O-'],
    'O+':  ['O+','O-'],
    'O-':  ['O-'],
}
ALL_GROUPS = ['A+','A-','B+','B-','AB+','AB-','O+','O-']

BADGES = [
    (1,  'Life Saver',  '🩸', '#C41230'),
    (3,  'Bronze Hero', '🥉', '#CD7F32'),
    (7,  'Silver Hero', '🥈', '#A8A9AD'),
    (15, 'Gold Hero',   '🥇', '#D4A843'),
    (25, 'Platinum',    '💎', '#56CCF2'),
]
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')

def get_badge(donations):
    badge = None
    for threshold, name, icon, color in BADGES:
        if donations >= threshold:
            badge = (name, icon, color)
    return badge

def clean_text(value):
    if value is None:
        return ''
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()

def normalize_email(value):
    return clean_text(value).lower()

def parse_optional_int(value):
    value = clean_text(value)
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None

def valid_phone(value):
    digits = re.sub(r'\D', '', '' if value is None else str(value))
    return 10 <= len(digits) <= 15

def login_input_issue(email, password):
    if not email:
        return 'Please enter your email address.'
    if not EMAIL_RE.match(email):
        return 'Please enter a valid email address.'
    if not password or not password.strip():
        return 'Please enter your password.'
    return None

def prepare_camp_participant(db, user, reg_data, fallback_location=''):
    reg_name = clean_text(reg_data.get('name')) or clean_text(user['name'])
    reg_phone = clean_text(reg_data.get('phone')) or clean_text(user['phone'])
    reg_blood_group = clean_text(reg_data.get('blood_group')) or user['blood_group']
    reg_location = clean_text(reg_data.get('location')) or clean_text(user['location']) or clean_text(fallback_location)
    reg_gender = clean_text(reg_data.get('gender'))
    reg_age = parse_optional_int(reg_data.get('age'))
    reg_weight = parse_optional_int(reg_data.get('weight'))
    effective_age = reg_age if reg_age is not None else (user['age'] if user['age'] else None)
    effective_weight = reg_weight if reg_weight is not None else (user['weight'] if user['weight'] else None)
    consent_value = reg_data.get('consent')
    consent = consent_value in (True, 1, '1', 'true', 'True', 'on', 'yes', 'Yes')
    issue = account_input_issue(
        reg_name,
        normalize_email(user['email']),
        reg_blood_group,
        reg_location,
        reg_phone,
        effective_age,
        effective_weight,
        1,
        1 if user_can_request(user) else 0
    )
    if not reg_gender:
        return user, 'Please select your gender to continue.'
    if not consent:
        return user, 'Please confirm your health consent to continue.'
    if issue:
        return user, issue
    if (
        not user_can_donate(user)
        or reg_name != clean_text(user['name'])
        or reg_phone != clean_text(user['phone'])
        or reg_blood_group != user['blood_group']
        or reg_location != clean_text(user['location'])
        or (effective_age or 0) != (user['age'] or 0)
        or (effective_weight or 0) != (user['weight'] or 0)
    ):
        db.execute(
            'UPDATE users SET name=?,phone=?,blood_group=?,location=?,age=?,weight=?,available=?,role=?,can_donate=? WHERE id=?',
            (
                reg_name,
                reg_phone,
                reg_blood_group,
                reg_location,
                effective_age or 0,
                effective_weight or 0,
                user['available'] if user_can_donate(user) else 1,
                'donor',
                1,
                user['id']
            )
        )
        user = db.execute('SELECT * FROM users WHERE id=?', (user['id'],)).fetchone()
    return user, donor_readiness_issue(user, require_available=False)

def account_input_issue(name, email, blood_group, location, phone, age, weight, can_donate, can_request, password=None):
    if not clean_text(name) or len(clean_text(name)) < 2:
        return 'Please enter your full name.'
    if not email or not EMAIL_RE.match(email):
        return 'Please enter a valid email address.'
    if blood_group not in ALL_GROUPS:
        return 'Please select a valid blood group.'
    if not clean_text(location) or len(clean_text(location)) < 2:
        return 'Please enter your city or location.'
    if not clean_text(phone) or not valid_phone(phone):
        return 'Please enter a valid phone number.'
    if password is not None and len(password) < 6:
        return 'Password must be at least 6 characters.'
    if can_donate:
        if age is None or age < 18 or age > 65:
            return 'Donor access requires age between 18 and 65.'
        if weight is None or weight < 45:
            return 'Donor access requires weight of at least 45 kg.'
    elif age is not None and (age < 1 or age > 120):
        return 'Please enter a valid age.'
    return None

def days_until_eligible(last_donation_date):
    """Donors must wait 90 days between donations."""
    if not last_donation_date:
        return 0
    last = datetime.fromisoformat(last_donation_date)
    wait_until = last + timedelta(days=90)
    remaining = (wait_until - datetime.now()).days
    return max(0, remaining)

def is_admin(user):
    return bool(user and user['role'] == 'admin')

def user_can_donate(user):
    return bool(user and not is_admin(user) and user['can_donate'])

def user_can_request(user):
    return bool(user and not is_admin(user) and user['can_request'])

def role_labels_for_flags(role, can_donate, can_request):
    labels = []
    if role == 'admin':
        labels.append('Admin')
    if can_donate:
        labels.append('Donor')
    if can_request:
        labels.append('Receiver')
    return labels or ['Member']

def user_role_labels(user):
    if not user:
        return []
    return role_labels_for_flags(user['role'], bool(user['can_donate']), bool(user['can_request']))

def capability_summary(can_donate, can_request):
    return ' + '.join(role_labels_for_flags('member', can_donate, can_request))

def user_role_summary(user):
    return ' + '.join(user_role_labels(user))

def donor_readiness_issue(donor, require_available=True):
    """Return a user-facing reason if a donor cannot donate right now."""
    if not donor or not user_can_donate(donor):
        return 'Only donor accounts can perform this action.'
    if not donor['is_active']:
        return 'Your account is inactive.'
    if require_available and not donor['available']:
        return 'Please mark yourself available before doing this.'
    if not donor['medical_ok']:
        return 'You are currently not medically eligible to donate.'
    wait_days = days_until_eligible(donor['last_donation'])
    if wait_days > 0:
        return f'You can donate again in {wait_days} day(s).'
    return None

def matched_donor_blood_group(user, requested_group=''):
    requested_group = clean_text(requested_group)
    if requested_group in ALL_GROUPS:
        return requested_group
    if user and clean_text(user['blood_group']) in ALL_GROUPS:
        return user['blood_group']
    return ''

def donor_group_match_issue(requester, donor):
    if not requester or not donor or not user_can_request(requester):
        return None
    required_group = matched_donor_blood_group(requester)
    if required_group and donor['blood_group'] != required_group:
        return f'Only {required_group} donors match your account blood group.'
    return None

def record_donation(db, donor_id, blood_group, donation_date, hospital_or_camp):
    db.execute(
        '''INSERT INTO donation_records(donor_id,blood_group,donation_date,hospital_or_camp)
           VALUES(?,?,?,?)''',
        (
            donor_id,
            blood_group,
            donation_date,
            clean_text(hospital_or_camp) or 'LifeLink Direct Request'
        )
    )

def get_donation_history(db, donor_id, limit=None):
    query = '''
        SELECT *
        FROM donation_records
        WHERE donor_id=?
        ORDER BY donation_date DESC
    '''
    params = [donor_id]
    if limit is not None:
        query += ' LIMIT ?'
        params.append(limit)
    return db.execute(query, params).fetchall()

def donation_history_seed_target(user):
    if not user or not user_can_donate(user):
        return 0
    return max(user['donations'] or 0, 8)

def ensure_user_donation_history(db, user):
    if not user or not user_can_donate(user):
        return user

    history = get_donation_history(db, user['id'])
    history_count = len(history)
    target_count = donation_history_seed_target(user)
    starter_sites = [
        'Red Cross Blood Camp',
        'City Care Hospital',
        'LifeLink Community Camp',
        'Government Blood Bank',
        'Apollo Donation Drive',
        'District Medical Camp',
    ]

    if history_count == 0 and target_count > 0:
        latest_date = None
        for offset in range(target_count, 0, -1):
            donation_date = (datetime.now() - timedelta(days=120 * offset)).replace(microsecond=0).isoformat()
            hospital_or_camp = starter_sites[(user['id'] + offset) % len(starter_sites)]
            record_donation(db, user['id'], user['blood_group'], donation_date, hospital_or_camp)
            latest_date = donation_date
        db.execute(
            'UPDATE users SET donations=?, last_donation=? WHERE id=?',
            (target_count, latest_date, user['id'])
        )
        db.commit()
        return db.execute('SELECT * FROM users WHERE id=?', (user['id'],)).fetchone()

    if history_count > target_count:
        latest_date = history[0]['donation_date'] if history else user['last_donation']
        db.execute(
            'UPDATE users SET donations=?, last_donation=? WHERE id=?',
            (history_count, latest_date, user['id'])
        )
        db.commit()
        return db.execute('SELECT * FROM users WHERE id=?', (user['id'],)).fetchone()

    if target_count > history_count:
        anchor_source = history[0]['donation_date'] if history else user['last_donation']
        anchor_date = datetime.fromisoformat(anchor_source) if anchor_source else (datetime.now() - timedelta(days=120))
        missing_count = target_count - history_count
        for offset in range(missing_count, 0, -1):
            donation_date = (anchor_date - timedelta(days=120 * offset)).replace(microsecond=0).isoformat()
            hospital_or_camp = starter_sites[(user['id'] + history_count + offset) % len(starter_sites)]
            record_donation(db, user['id'], user['blood_group'], donation_date, hospital_or_camp)
        latest_date = history[0]['donation_date'] if history else user['last_donation']
        db.execute(
            'UPDATE users SET donations=?, last_donation=? WHERE id=?',
            (target_count, latest_date, user['id'])
        )
        db.commit()
        return db.execute('SELECT * FROM users WHERE id=?', (user['id'],)).fetchone()

    return user

# ── DB ──────────────────────────────────────────────────────────
def get_db():
    conn = sqlite3.connect(DATABASE, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    conn.execute('PRAGMA journal_mode = WAL')
    conn.execute('PRAGMA busy_timeout = 30000')
    return conn

def ensure_user_capability_columns(conn):
    cols = {row['name'] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
    if 'can_donate' not in cols:
        conn.execute('ALTER TABLE users ADD COLUMN can_donate INTEGER DEFAULT 0')
    if 'can_request' not in cols:
        conn.execute('ALTER TABLE users ADD COLUMN can_request INTEGER DEFAULT 0')
    conn.execute(
        '''UPDATE users
           SET can_donate=CASE WHEN role='donor' THEN 1 ELSE can_donate END,
               can_request=CASE WHEN role='receiver' THEN 1 ELSE can_request END
           WHERE role!='admin' AND can_donate=0 AND can_request=0'''
    )

def ensure_hospital_request_columns(conn):
    cols = {row['name'] for row in conn.execute("PRAGMA table_info(hospital_requests)").fetchall()}
    if 'responder_id' not in cols:
        conn.execute('ALTER TABLE hospital_requests ADD COLUMN responder_id INTEGER')
    if 'responder_name' not in cols:
        conn.execute("ALTER TABLE hospital_requests ADD COLUMN responder_name TEXT DEFAULT ''")
    if 'responder_contact' not in cols:
        conn.execute("ALTER TABLE hospital_requests ADD COLUMN responder_contact TEXT DEFAULT ''")
    if 'response_message' not in cols:
        conn.execute("ALTER TABLE hospital_requests ADD COLUMN response_message TEXT DEFAULT ''")
    if 'responded_at' not in cols:
        conn.execute('ALTER TABLE hospital_requests ADD COLUMN responded_at TEXT DEFAULT NULL')

def sync_completed_requests_to_donation_records(conn):
    conn.execute(
        '''INSERT INTO donation_records(donor_id,blood_group,donation_date,hospital_or_camp)
           SELECT
               r.donor_id,
               r.blood_group,
               COALESCE(NULLIF(r.updated_at,''), r.created_at),
               CASE
                   WHEN TRIM(COALESCE(r.hospital,'')) != '' THEN TRIM(r.hospital)
                   ELSE 'LifeLink Direct Request'
               END
           FROM requests r
           WHERE r.status='completed'
             AND NOT EXISTS (
                 SELECT 1
                 FROM donation_records dr
                 WHERE dr.donor_id = r.donor_id
                   AND dr.blood_group = r.blood_group
                   AND dr.donation_date = COALESCE(NULLIF(r.updated_at,''), r.created_at)
                   AND dr.hospital_or_camp = CASE
                       WHEN TRIM(COALESCE(r.hospital,'')) != '' THEN TRIM(r.hospital)
                       ELSE 'LifeLink Direct Request'
                   END
             )'''
    )

def sync_missing_donation_history(conn):
    seed_locations = [
        'Red Cross Blood Camp',
        'City Care Hospital',
        'LifeLink Community Camp',
        'Government Blood Bank',
        'Apollo Donation Drive',
        'District Medical Camp',
    ]
    donors = conn.execute(
        '''SELECT id,blood_group,donations,last_donation
           FROM users
           WHERE can_donate=1 AND donations>0
           ORDER BY id'''
    ).fetchall()
    for donor in donors:
        existing_count = conn.execute(
            'SELECT COUNT(*) FROM donation_records WHERE donor_id=?',
            (donor['id'],)
        ).fetchone()[0]
        missing_count = max(0, donor['donations'] - existing_count)
        if missing_count == 0:
            continue
        latest_record = conn.execute(
            'SELECT donation_date FROM donation_records WHERE donor_id=? ORDER BY donation_date DESC LIMIT 1',
            (donor['id'],)
        ).fetchone()
        if latest_record:
            anchor_date = datetime.fromisoformat(latest_record['donation_date'])
        elif donor['last_donation']:
            anchor_date = datetime.fromisoformat(donor['last_donation'])
        else:
            anchor_date = datetime.now() - timedelta(days=120)
        for offset in range(missing_count, 0, -1):
            donation_date = (anchor_date - timedelta(days=120 * offset)).replace(microsecond=0).isoformat()
            hospital_or_camp = seed_locations[(donor['id'] + offset) % len(seed_locations)]
            conn.execute(
                '''INSERT INTO donation_records(donor_id,blood_group,donation_date,hospital_or_camp)
                   VALUES(?,?,?,?)''',
                (donor['id'], donor['blood_group'], donation_date, hospital_or_camp)
            )

def sync_demo_matching_requests(conn):
    demo_requests_per_donor = 6
    accepted_history_per_donor = 2
    city_map = {
        'A+': 'Pune',
        'A-': 'Delhi',
        'B+': 'Mumbai',
        'B-': 'Hyderabad',
        'AB+': 'Bangalore',
        'AB-': 'Mumbai',
        'O+': 'Hyderabad',
        'O-': 'Chennai',
    }
    receiver_name_bank = {
        'A+': ['Neha Kulkarni', 'Pallavi Joshi', 'Ritika Sethi', 'Ishani Mehra', 'Kavita Desai', 'Tanvi Arora', 'Megha Kapoor', 'Rashi Menon'],
        'A-': ['Nivedita Rao', 'Aarti Menon', 'Bhavna Kapoor', 'Esha Nair', 'Mitali Bedi', 'Roshni Iyer', 'Suhani Khanna', 'Nupur Joshi'],
        'B+': ['Harleen Kaur', 'Komal Shah', 'Sakshi Tiwari', 'Riya Malhotra', 'Palak Anand', 'Sonal Verma', 'Madhuri Jain', 'Pihu Arora'],
        'B-': ['Farah Siddiqui', 'Nagma Shaikh', 'Shalini Reddy', 'Preeti Rawat', 'Monika Das', 'Juhi Saxena', 'Saloni Bhatia', 'Rimsha Khan'],
        'AB+': ['Ishita Kapoor', 'Mansi Jain', 'Charu Bhatia', 'Nikita Rao', 'Diya Talwar', 'Sanya Mehta', 'Mahi Desai', 'Rhea Kulshreshtha'],
        'AB-': ['Ayesha Khan', 'Lavanya Iyer', 'Radhika Sen', 'Meenal Patil', 'Trisha Dutta', 'Shruti Nambiar', 'Zoya Merchant', 'Aarna Joseph'],
        'O+': ['Niharika Joshi', 'Garima Khanna', 'Shweta Kulshreshtha', 'Priyanka Nanda', 'Ritu Chowdhury', 'Megha Soman', 'Apeksha Menon', 'Tanya Sharma'],
        'O-': ['Sunita Rajan', 'Deepika Pillai', 'Asha Thomas', 'Reema Puri', 'Vidhi Batra', 'Karishma Nair', 'Mona George', 'Rupal Dhingra'],
    }
    hospital_labels = [
        'Emergency Ward',
        'Surgery Unit',
        'Care Center',
        'Recovery Block',
        'Critical Desk',
        'Support Unit',
    ]
    urgency_cycle = ['critical', 'urgent', 'normal', 'urgent', 'normal', 'critical']
    units_cycle = [2, 1, 1, 2, 1, 2]
    accepted_labels = ['Follow-up Desk', 'Coordination Unit']
    accepted_urgency_cycle = ['urgent', 'normal']
    accepted_units_cycle = [1, 2]

    def blood_group_slug(blood_group):
        return blood_group.lower().replace('+', 'plus').replace('-', 'minus')

    def ensure_receiver_id(blood_group, slot_number):
        slug = blood_group_slug(blood_group)
        email = f'match-{slug}-{slot_number}@demo.com'
        names = receiver_name_bank.get(blood_group, [])
        name = names[(slot_number - 1) % len(names)] if names else f'{blood_group} Match Account'
        existing = conn.execute('SELECT id FROM users WHERE email=?', (email,)).fetchone()
        group_index = ALL_GROUPS.index(blood_group) + 11
        phone = f'+91 900{group_index:02d}{slot_number:02d}123'
        location = city_map.get(blood_group, 'Hyderabad')
        bio = f'{blood_group} receiver profile created for dashboard match requests.'
        if existing:
            conn.execute(
                '''UPDATE users
                   SET name=?,role='receiver',can_request=1,can_donate=0,blood_group=?,location=?,phone=?,age=?,available=1,bio=?,is_active=1
                   WHERE id=?''',
                (name, blood_group, location, phone, 29, bio, existing['id'])
            )
            return existing['id']
        conn.execute(
            '''INSERT INTO users(name,email,password,role,blood_group,location,phone,age,available,donations,avg_rating,weight,bio)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (
                name,
                email,
                generate_password_hash('demo123'),
                'receiver',
                blood_group,
                location,
                phone,
                29,
                1,
                0,
                0.0,
                0,
                bio
            )
        )
        ensure_user_capability_columns(conn)
        return conn.execute('SELECT id FROM users WHERE email=?', (email,)).fetchone()['id']

    base = datetime.now()
    refresh_cutoff = (base - timedelta(hours=36)).isoformat()

    for blood_group in ALL_GROUPS:
        donors = conn.execute(
            '''SELECT id
               FROM users
               WHERE can_donate=1 AND blood_group=? AND is_active=1
               ORDER BY donations DESC, id''',
            (blood_group,)
        ).fetchall()
        if not donors:
            continue

        receiver_ids = [
            ensure_receiver_id(blood_group, slot + 1)
            for slot in range(demo_requests_per_donor + accepted_history_per_donor)
        ]

        for donor_index, donor in enumerate(donors):
            for slot in range(demo_requests_per_donor):
                receiver_id = receiver_ids[slot]
                hospital = f'LifeLink Match Board - {blood_group} {hospital_labels[slot]}'
                urgency = urgency_cycle[slot]
                units = units_cycle[slot]
                created_offset = 2 + slot + (donor_index * demo_requests_per_donor)
                created_at = (base - timedelta(hours=created_offset)).replace(microsecond=0).isoformat()
                expires_at = (base + timedelta(hours=max(1, 48 - created_offset))).replace(microsecond=0).isoformat()
                message = (
                    f'{blood_group} blood needed for {hospital_labels[slot].lower()}. '
                    f'Demo dashboard match request {slot + 1}.'
                )
                existing = conn.execute(
                    '''SELECT id,status,created_at
                       FROM requests
                       WHERE receiver_id=? AND donor_id=? AND blood_group=? AND hospital=?''',
                    (receiver_id, donor['id'], blood_group, hospital)
                ).fetchone()

                if existing:
                    if existing['status'] != 'pending' or existing['created_at'] < refresh_cutoff:
                        conn.execute(
                            '''UPDATE requests
                               SET units=?, urgency=?, message=?, status='pending', hospital=?, created_at=?, updated_at=?, expires_at=?
                               WHERE id=?''',
                            (
                                units,
                                urgency,
                                message,
                                hospital,
                                created_at,
                                created_at,
                                expires_at,
                                existing['id']
                            )
                        )
                    continue

                conn.execute(
                    '''INSERT INTO requests(receiver_id,donor_id,blood_group,units,urgency,message,status,hospital,created_at,updated_at,expires_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                    (
                        receiver_id,
                        donor['id'],
                        blood_group,
                        units,
                        urgency,
                        message,
                        'pending',
                        hospital,
                        created_at,
                        created_at,
                        expires_at
                    )
                )

            for slot in range(accepted_history_per_donor):
                receiver_id = receiver_ids[demo_requests_per_donor + slot]
                hospital = f'LifeLink Match Board - {blood_group} Accepted {accepted_labels[slot]}'
                urgency = accepted_urgency_cycle[slot]
                units = accepted_units_cycle[slot]
                created_offset = 1 + slot + (donor_index * accepted_history_per_donor)
                created_at = (base - timedelta(hours=created_offset)).replace(microsecond=0).isoformat()
                updated_at = (base - timedelta(minutes=20 + slot * 10)).replace(microsecond=0).isoformat()
                expires_at = (base + timedelta(hours=24)).replace(microsecond=0).isoformat()
                message = (
                    f'{blood_group} blood request already accepted for {accepted_labels[slot].lower()}. '
                    f'Demo request history entry {slot + 1}.'
                )
                existing = conn.execute(
                    '''SELECT id,status,created_at
                       FROM requests
                       WHERE receiver_id=? AND donor_id=? AND blood_group=? AND hospital=?''',
                    (receiver_id, donor['id'], blood_group, hospital)
                ).fetchone()

                if existing:
                    if existing['status'] != 'accepted' or existing['created_at'] < refresh_cutoff:
                        conn.execute(
                            '''UPDATE requests
                               SET units=?, urgency=?, message=?, status='accepted', hospital=?, created_at=?, updated_at=?, expires_at=?
                               WHERE id=?''',
                            (
                                units,
                                urgency,
                                message,
                                hospital,
                                created_at,
                                updated_at,
                                expires_at,
                                existing['id']
                            )
                        )
                    continue

                conn.execute(
                    '''INSERT INTO requests(receiver_id,donor_id,blood_group,units,urgency,message,status,hospital,created_at,updated_at,expires_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                    (
                        receiver_id,
                        donor['id'],
                        blood_group,
                        units,
                        urgency,
                        message,
                        'accepted',
                        hospital,
                        created_at,
                        updated_at,
                        expires_at
                    )
                )

def sync_demo_matching_donors(conn):
    min_donors_per_group = 6
    first_names = [
        'Aarav', 'Vivaan', 'Ananya', 'Rhea', 'Kabir', 'Ishaan', 'Mira', 'Diya',
        'Arnav', 'Kunal', 'Saanvi', 'Reyansh', 'Tara', 'Dev', 'Aditi', 'Nitin',
        'Rohan', 'Simran', 'Yash', 'Naina', 'Varun', 'Ira', 'Manav', 'Pooja',
        'Kartik', 'Shraya', 'Vedant', 'Anika', 'Ritesh', 'Snehal'
    ]
    last_names = [
        'Sharma', 'Patel', 'Rao', 'Khanna', 'Iyer', 'Mehta', 'Gupta', 'Menon',
        'Kulkarni', 'Kapoor', 'Saxena', 'Reddy', 'Verma', 'Desai', 'Bhatia', 'Joshi',
        'Malhotra', 'Nair', 'Sethi', 'Arora'
    ]
    city_bank = {
        'A+': ['Hyderabad', 'Pune', 'Bangalore', 'Chennai', 'Delhi', 'Mumbai'],
        'A-': ['Delhi', 'Hyderabad', 'Chennai', 'Pune', 'Bangalore', 'Mumbai'],
        'B+': ['Mumbai', 'Delhi', 'Hyderabad', 'Pune', 'Bangalore', 'Chennai'],
        'B-': ['Hyderabad', 'Delhi', 'Chennai', 'Mumbai', 'Pune', 'Bangalore'],
        'AB+': ['Bangalore', 'Hyderabad', 'Chennai', 'Mumbai', 'Pune', 'Delhi'],
        'AB-': ['Mumbai', 'Pune', 'Hyderabad', 'Bangalore', 'Delhi', 'Chennai'],
        'O+': ['Hyderabad', 'Mumbai', 'Bangalore', 'Chennai', 'Pune', 'Delhi'],
        'O-': ['Chennai', 'Bangalore', 'Mumbai', 'Delhi', 'Hyderabad', 'Pune'],
    }

    def donor_slug(blood_group):
        return blood_group.lower().replace('+', 'plus').replace('-', 'minus')

    def donor_name(group_index, candidate_index):
        first = first_names[(group_index * 5 + candidate_index * 2) % len(first_names)]
        last = last_names[(group_index * 3 + candidate_index) % len(last_names)]
        return f'{first} {last}'

    for group_index, blood_group in enumerate(ALL_GROUPS):
        active_count = conn.execute(
            'SELECT COUNT(*) FROM users WHERE can_donate=1 AND blood_group=? AND is_active=1',
            (blood_group,)
        ).fetchone()[0]
        candidate_index = 1
        while active_count < min_donors_per_group:
            email = f'donor-{donor_slug(blood_group)}-{candidate_index}@demo.com'
            location = city_bank[blood_group][(candidate_index - 1) % len(city_bank[blood_group])]
            name = donor_name(group_index, candidate_index)
            age = 22 + ((group_index * 2 + candidate_index * 3) % 17)
            weight = 52 + ((group_index * 4 + candidate_index * 5) % 26)
            donations = 3 + ((group_index + candidate_index * 2) % 11)
            avg_rating = round(4.1 + (((group_index * 2) + candidate_index) % 9) * 0.1, 1)
            phone = f'+91 93{group_index + 10:02d}{candidate_index:02d}56{group_index + 10:02d}'
            bio = f'{blood_group} donor available for blood requests, emergency calls, and camp registrations.'
            existing = conn.execute('SELECT id FROM users WHERE email=?', (email,)).fetchone()

            if existing:
                conn.execute(
                    '''UPDATE users
                       SET name=?,role='donor',can_donate=1,can_request=0,blood_group=?,location=?,phone=?,age=?,available=1,
                           donations=?,avg_rating=?,weight=?,bio=?,is_active=1
                       WHERE id=?''',
                    (
                        name,
                        blood_group,
                        location,
                        phone,
                        age,
                        donations,
                        avg_rating,
                        weight,
                        bio,
                        existing['id']
                    )
                )
            else:
                conn.execute(
                    '''INSERT INTO users(name,email,password,role,can_donate,can_request,blood_group,location,phone,age,available,donations,avg_rating,weight,bio,is_active)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (
                        name,
                        email,
                        generate_password_hash('demo123'),
                        'donor',
                        1,
                        0,
                        blood_group,
                        location,
                        phone,
                        age,
                        1,
                        donations,
                        avg_rating,
                        weight,
                        bio,
                        1
                    )
                )
            candidate_index += 1
            active_count = conn.execute(
                'SELECT COUNT(*) FROM users WHERE can_donate=1 AND blood_group=? AND is_active=1',
                (blood_group,)
            ).fetchone()[0]

def sync_demo_ratings(conn):
    def fallback_avg_rating(donations):
        if not donations or donations <= 0:
            return 0.0
        return round(min(4.9, 4.1 + min(donations, 8) * 0.1), 1)

    feedback_templates = [
        'Very kind donor and reached on time.',
        'Smooth donation experience and helpful communication.',
        'Reliable support during an urgent situation.',
        'Professional, calm, and quick to respond.',
        'Helped our family when we really needed it.',
        'Friendly donor and the whole process felt easy.',
    ]
    demo_completed = conn.execute(
        '''SELECT r.id,r.receiver_id,r.donor_id,r.updated_at,r.created_at,d.avg_rating
           FROM requests r
           JOIN users ru ON ru.id=r.receiver_id
           JOIN users d ON d.id=r.donor_id
           WHERE r.status='completed'
             AND ru.email LIKE '%@demo.com'
             AND d.email LIKE '%@demo.com'
           ORDER BY r.id'''
    ).fetchall()
    donor_request_map = {}
    for req in demo_completed:
        donor_request_map.setdefault(req['donor_id'], []).append(req)

    for donor_id, donor_requests in donor_request_map.items():
        target = 4.6
        rated_target = donor_requests[0]['avg_rating'] or 0
        if rated_target and rated_target > 0:
            target = min(5.0, max(4.0, float(rated_target)))
        full_stars = int(target)
        bonus_count = max(0, min(len(donor_requests), round((target - full_stars) * len(donor_requests))))

        for index, req in enumerate(donor_requests):
            if conn.execute('SELECT id FROM ratings WHERE request_id=?', (req['id'],)).fetchone():
                continue
            stars = full_stars + (1 if index < bonus_count else 0)
            stars = max(4, min(5, stars))
            feedback = feedback_templates[(req['id'] + req['donor_id']) % len(feedback_templates)]
            created_at = req['updated_at'] or req['created_at'] or datetime.now().isoformat()
            conn.execute(
                '''INSERT INTO ratings(request_id,receiver_id,donor_id,stars,feedback,created_at)
                   VALUES(?,?,?,?,?,?)''',
                (
                    req['id'],
                    req['receiver_id'],
                    req['donor_id'],
                    stars,
                    feedback,
                    created_at
                )
            )

    donor_averages = conn.execute(
        'SELECT donor_id, ROUND(AVG(stars),1) avg_rating FROM ratings GROUP BY donor_id'
    ).fetchall()
    for row in donor_averages:
        conn.execute('UPDATE users SET avg_rating=? WHERE id=?', (row['avg_rating'], row['donor_id']))

    unrated_donors = conn.execute(
        '''SELECT id, donations
           FROM users
           WHERE can_donate=1 AND is_active=1 AND donations > 0 AND COALESCE(avg_rating, 0) <= 0'''
    ).fetchall()
    for donor in unrated_donors:
        conn.execute(
            'UPDATE users SET avg_rating=? WHERE id=?',
            (fallback_avg_rating(donor['donations']), donor['id'])
        )

def init_db():
    conn = get_db()
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS users (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            name             TEXT NOT NULL,
            email            TEXT UNIQUE NOT NULL,
            password         TEXT NOT NULL,
            role             TEXT NOT NULL CHECK(role IN ('donor','receiver','admin')),
            can_donate       INTEGER DEFAULT 0,
            can_request      INTEGER DEFAULT 0,
            blood_group      TEXT NOT NULL,
            location         TEXT NOT NULL,
            phone            TEXT DEFAULT '',
            age              INTEGER DEFAULT 0,
            available        INTEGER DEFAULT 1,
            donations        INTEGER DEFAULT 0,
            avg_rating       REAL DEFAULT 0.0,
            last_donation    TEXT DEFAULT NULL,
            weight           INTEGER DEFAULT 0,
            medical_ok       INTEGER DEFAULT 1,
            bio              TEXT DEFAULT '',
            is_active        INTEGER DEFAULT 1,
            created_at       TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS requests (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            receiver_id      INTEGER NOT NULL REFERENCES users(id),
            donor_id         INTEGER NOT NULL REFERENCES users(id),
            blood_group      TEXT NOT NULL,
            units            INTEGER DEFAULT 1,
            urgency          TEXT DEFAULT 'normal',
            message          TEXT DEFAULT '',
            status           TEXT DEFAULT 'pending',
            hospital         TEXT DEFAULT '',
            expires_at       TEXT DEFAULT NULL,
            created_at       TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at       TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS notifications (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id          INTEGER NOT NULL REFERENCES users(id),
            title            TEXT NOT NULL,
            body             TEXT NOT NULL,
            kind             TEXT DEFAULT 'info',
            is_read          INTEGER DEFAULT 0,
            created_at       TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS ratings (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            request_id       INTEGER UNIQUE NOT NULL REFERENCES requests(id),
            receiver_id      INTEGER NOT NULL REFERENCES users(id),
            donor_id         INTEGER NOT NULL REFERENCES users(id),
            stars            INTEGER NOT NULL,
            feedback         TEXT DEFAULT '',
            created_at       TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS sos_alerts (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            sender_id        INTEGER NOT NULL REFERENCES users(id),
            blood_group      TEXT NOT NULL,
            location         TEXT NOT NULL,
            message          TEXT DEFAULT '',
            is_resolved      INTEGER DEFAULT 0,
            created_at       TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS messages (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            request_id       INTEGER NOT NULL REFERENCES requests(id),
            sender_id        INTEGER NOT NULL REFERENCES users(id),
            body             TEXT NOT NULL,
            is_read          INTEGER DEFAULT 0,
            created_at       TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS camps (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            title            TEXT NOT NULL,
            organizer        TEXT NOT NULL,
            location         TEXT NOT NULL,
            address          TEXT DEFAULT '',
            date             TEXT NOT NULL,
            time             TEXT DEFAULT '9:00 AM',
            description      TEXT DEFAULT '',
            blood_groups     TEXT DEFAULT 'All',
            slots_total      INTEGER DEFAULT 50,
            slots_booked     INTEGER DEFAULT 0,
            created_by       INTEGER REFERENCES users(id),
            created_at       TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS camp_registrations (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            camp_id          INTEGER NOT NULL REFERENCES camps(id),
            user_id          INTEGER NOT NULL REFERENCES users(id),
            created_at       TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(camp_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS blood_inventory (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            blood_group      TEXT NOT NULL,
            units_available  INTEGER DEFAULT 0,
            blood_bank       TEXT NOT NULL,
            location         TEXT NOT NULL,
            updated_at       TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_by       INTEGER REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS hospital_requests (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            hospital_name    TEXT NOT NULL,
            blood_group      TEXT NOT NULL,
            units_required   INTEGER NOT NULL,
            location         TEXT NOT NULL,
            contact_number   TEXT NOT NULL,
            request_date     TEXT DEFAULT CURRENT_TIMESTAMP,
            status           TEXT DEFAULT 'pending',
            responder_id     INTEGER REFERENCES users(id),
            responder_name   TEXT DEFAULT '',
            responder_contact TEXT DEFAULT '',
            response_message TEXT DEFAULT '',
            responded_at     TEXT DEFAULT NULL
        );
        CREATE TABLE IF NOT EXISTS donation_records (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            donor_id         INTEGER NOT NULL REFERENCES users(id),
            blood_group      TEXT NOT NULL,
            donation_date    TEXT NOT NULL,
            hospital_or_camp TEXT NOT NULL
        );
    ''')
    ensure_user_capability_columns(conn)
    ensure_hospital_request_columns(conn)
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_donation_records_donor_date ON donation_records(donor_id, donation_date DESC)'
    )
    sync_completed_requests_to_donation_records(conn)
    sync_missing_donation_history(conn)
    conn.commit()

    # Seed demo data
    if conn.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0:
        pw  = generate_password_hash('demo123')
        adm = generate_password_hash('admin123')
        conn.executemany(
            'INSERT INTO users(name,email,password,role,blood_group,location,phone,age,available,donations,avg_rating,weight,bio) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
            [
                ('Admin',            'admin@lifelink.com',   adm, 'admin',    'O+', 'Hyderabad', '',                30, 1,  0, 0.0, 0,  'System administrator'),
                ('Arjun Sharma',     'arjun@demo.com',       pw,  'donor',    'O+', 'Hyderabad', '+91 98765 43210', 28, 1,  7, 4.5, 72, 'Regular donor since 2019. Happy to help!'),
                ('Priya Nair',       'priya@demo.com',       pw,  'donor',    'A+', 'Mumbai',    '+91 87654 32109', 25, 1,  4, 4.8, 58, 'Nurse by profession, donor by heart.'),
                ('Rahul Verma',      'rahul@demo.com',       pw,  'donor',    'B+', 'Delhi',     '+91 76543 21098', 31, 1, 11, 4.2, 80, 'Fitness enthusiast and frequent donor.'),
                ('Sneha Reddy',      'sneha@demo.com',       pw,  'donor',    'AB+','Hyderabad', '+91 65432 10987', 27, 1,  2, 4.9, 62, 'AB+ universal plasma donor.'),
                ('Vikram Singh',     'vikram@demo.com',      pw,  'donor',    'O-', 'Bangalore', '+91 54321 09876', 36, 1, 15, 4.7, 85, 'O- universal donor. Available 24/7 for emergencies.'),
                ('Kavya Iyer',       'kavya@demo.com',       pw,  'donor',    'A-', 'Chennai',   '+91 43210 98765', 23, 1,  1, 0.0, 55, 'New donor, excited to save lives!'),
                ('Mohammed Ali',     'mali@demo.com',        pw,  'donor',    'B-', 'Hyderabad', '+91 32109 87654', 29, 1,  3, 4.3, 78, 'B- donor available on weekends.'),
                ('Deepa Krishnan',   'deepa@demo.com',       pw,  'donor',    'AB-','Pune',      '+91 21098 76543', 33, 1,  0, 0.0, 60, 'AB- rare blood group donor.'),
                ('Sanjay Patil',     'sanjay@demo.com',      pw,  'donor',    'B+', 'Pune',      '+91 91234 56780', 34, 1,  9, 4.6, 82, 'Blood donation is my monthly ritual. B+ hero.'),
                ('Meera Joshi',      'meera@demo.com',       pw,  'donor',    'O+', 'Chennai',   '+91 80123 45679', 26, 1,  6, 4.4, 56, 'Running and donating — two things I love.'),
                ('Aditya Kumar',     'aditya@demo.com',      pw,  'donor',    'A+', 'Bangalore', '+91 70012 34568', 30, 1, 12, 4.8, 75, 'Engineer by day, lifesaver on weekends.'),
                ('Lakshmi Rao',      'lakshmi@demo.com',     pw,  'donor',    'AB+','Chennai',   '+91 99887 76655', 29, 1,  5, 4.7, 60, 'AB+ donor — can help almost anyone!'),
                ('Ravi Chandran',    'ravi@demo.com',        pw,  'donor',    'O-', 'Mumbai',    '+91 88776 65544', 40, 1, 20, 5.0, 88, 'Universal donor. 20 donations and counting!'),
                ('Pooja Sharma',     'pooja@demo.com',       pw,  'donor',    'B-', 'Delhi',     '+91 77665 54433', 27, 1,  2, 4.1, 54, 'Rare B- donor, proud to help when called.'),
                ('Nikhil Menon',     'nikhil@demo.com',      pw,  'donor',    'A-', 'Hyderabad', '+91 66554 43322', 32, 1,  8, 4.3, 79, 'A- donor — always ready for emergencies.'),
                ('Harshitha',        'harshitha@demo.com',   pw,  'receiver', 'B+', 'Mumbai',    '+91 99000 11223', 24, 1,  0, 0.0, 0,  'Looking for B+ donors in Mumbai area.'),
                ('Rohan Gupta',      'rohan@demo.com',       pw,  'receiver', 'B+', 'Hyderabad', '+91 11111 22222', 32, 1,  0, 0.0, 0,  ''),
                ('Ananya Patel',     'ananya@demo.com',      pw,  'receiver', 'O+', 'Mumbai',    '+91 33333 44444', 45, 1,  0, 0.0, 0,  ''),
                ('Kiran Mehta',      'kiran@demo.com',       pw,  'receiver', 'A+', 'Pune',      '+91 55555 66666', 38, 1,  0, 0.0, 0,  ''),
                ('Divya Suresh',     'divya@demo.com',       pw,  'receiver', 'AB-','Bangalore', '+91 44444 55555', 29, 1,  0, 0.0, 0,  'Seeking AB- donors for my father.'),
                ('Sundar Rajan',     'sundar@demo.com',      pw,  'receiver', 'O-', 'Chennai',   '+91 22222 33333', 52, 1,  0, 0.0, 0,  'Post-surgery recovery, O- needed urgently.'),
                ('Nisha Agarwal',    'nisha@demo.com',       pw,  'receiver', 'A-', 'Delhi',     '+91 66666 77777', 36, 1,  0, 0.0, 0,  ''),
                ('Pradeep Yadav',    'pradeep@demo.com',     pw,  'receiver', 'B-', 'Hyderabad', '+91 88888 99999', 41, 1,  0, 0.0, 0,  ''),
            ]
        )
        ensure_user_capability_columns(conn)
        conn.commit()

        # Seed blood camps
        conn.executemany(
            'INSERT INTO camps(title,organizer,location,address,date,time,description,blood_groups,slots_total,slots_booked,created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
            [
                ('World Blood Donor Day Camp','Red Cross Society','Hyderabad','Hitec City Community Hall',
                 (datetime.now()+timedelta(days=7)).strftime('%Y-%m-%d'),'9:00 AM - 4:00 PM',
                 'Annual blood donation drive. All blood groups welcome. Free health checkup included.','All',100,38,1),
                ('Apollo Hospital Drive','Apollo Hospitals','Mumbai','Apollo Hospital, Andheri',
                 (datetime.now()+timedelta(days=14)).strftime('%Y-%m-%d'),'10:00 AM - 2:00 PM',
                 'Urgent need for O- and AB- donors. Free snacks and certificate provided.','O-,AB-',40,15,1),
                ('College Blood Camp','NSS Unit - IIT Delhi','Delhi','IIT Delhi Campus, Gate 2',
                 (datetime.now()+timedelta(days=3)).strftime('%Y-%m-%d'),'8:00 AM - 5:00 PM',
                 'Annual blood donation camp organized by students for students.','All',200,87,1),
                ('Government Hospital Camp','District Health Dept','Bangalore','Victoria Hospital, Majestic',
                 (datetime.now()+timedelta(days=21)).strftime('%Y-%m-%d'),'9:00 AM - 1:00 PM',
                 'Government sponsored camp. Priority given to rare blood groups.','B-,AB-,O-',60,12,1),
                ('Rotary Club Mega Drive','Rotary Club of Mumbai','Mumbai','NSCI Dome, Worli',
                 (datetime.now()+timedelta(days=5)).strftime('%Y-%m-%d'),'8:00 AM - 6:00 PM',
                 'Mega drive targeting 500 units. Refreshments, certificates and lucky draw for all donors.','All',500,210,1),
                ('AIIMS Emergency Camp','AIIMS Delhi','Delhi','AIIMS Main Campus, Ansari Nagar',
                 (datetime.now()+timedelta(days=2)).strftime('%Y-%m-%d'),'7:00 AM - 3:00 PM',
                 'Critical shortage in AIIMS blood bank. All groups needed urgently. Walk-ins welcome.','A+,A-,B+,O+',80,65,1),
                ('Chennai Super Drive','Tamil Nadu Blood Bank Authority','Chennai','Jawaharlal Nehru Stadium',
                 (datetime.now()+timedelta(days=10)).strftime('%Y-%m-%d'),'9:00 AM - 5:00 PM',
                 'State-level blood donation event. Free medical consultation and iron supplements for donors.','All',300,102,1),
                ('Tata Memorial Cancer Camp','Tata Memorial Hospital','Mumbai','Tata Memorial Hospital, Parel',
                 (datetime.now()+timedelta(days=18)).strftime('%Y-%m-%d'),'10:00 AM - 4:00 PM',
                 'Dedicated drive for cancer patients requiring frequent transfusions. O- and AB- critically needed.','O-,AB-,B-',75,28,1),
                ('Bangalore IT Gives Back','NASSCOM & Infosys Foundation','Bangalore','Infosys Campus, Electronic City',
                 (datetime.now()+timedelta(days=12)).strftime('%Y-%m-%d'),'9:00 AM - 2:00 PM',
                 'Tech community blood drive. Corporate employees and public both welcome. Lunch provided.','All',250,143,1),
                ('Pune Corporate Camp','Wipro & Cognizant CSR','Pune','Hinjewadi Phase 2 Community Center',
                 (datetime.now()+timedelta(days=25)).strftime('%Y-%m-%d'),'8:30 AM - 3:00 PM',
                 'Joint corporate CSR initiative. Rare blood group donors get priority slots and special recognition.','B-,AB-,O-,A-',120,34,1),
            ]
        )

        # Seed sample requests so analytics charts have data
        # user IDs: 1=Admin, 2=Arjun(O+donor), 3=Priya(A+donor), 4=Rahul(B+donor),
        # 5=Sneha(AB+donor), 6=Vikram(O-donor), 7=Kavya(A-donor), 8=MohammedAli(B-donor),
        # 9=Deepa(AB-donor), 10=Sanjay(B+donor), 11=Meera(O+donor), 12=Aditya(A+donor),
        # 13=Lakshmi(AB+donor), 14=Ravi(O-donor), 15=Pooja(B-donor), 16=Nikhil(A-donor),
        # 17=Harshitha(B+receiver), 18=Rohan(B+receiver), 19=Ananya(O+receiver),
        # 20=Kiran(A+receiver), 21=Divya(AB-receiver), 22=Sundar(O-receiver),
        # 23=Nisha(A-receiver), 24=Pradeep(B-receiver)
        base = datetime.now()
        sample_requests = [
            # (receiver_id, donor_id, blood_group, units, urgency, message, status, hospital, days_ago)
            (18, 2,  'O+',  1, 'normal',   'Needed for surgery next week.',        'completed', 'KIMS Hospital',        60),
            (19, 11, 'O+',  2, 'urgent',   'Post-accident transfusion needed.',    'completed', 'Apollo Mumbai',        55),
            (20, 3,  'A+',  1, 'normal',   'Pre-surgery donation required.',       'completed', 'Fortis Pune',          50),
            (20, 12, 'A+',  1, 'urgent',   'Immediate need for thalassemia child.','completed', 'Rainbow Children',     45),
            (21, 9,  'AB-', 1, 'critical', 'My father needs AB- urgently!',        'completed', 'Manipal Bangalore',    40),
            (22, 6,  'O-',  2, 'critical', 'Cancer patient on chemo needs O-.',    'completed', 'Tata Memorial',        35),
            (23, 7,  'A-',  1, 'normal',   'Scheduled transfusion for anemia.',    'completed', 'AIIMS Delhi',          30),
            (24, 8,  'B-',  1, 'urgent',   'B- required for kidney patient.',      'completed', 'Global Hospitals',     25),
            (18, 4,  'B+',  1, 'normal',   'Monthly transfusion for thalassemia.', 'accepted',  'Care Hospital',        10),
            (19, 2,  'O+',  1, 'urgent',   'Emergency bypass surgery tomorrow.',   'accepted',  'Yashoda Hospital',     8),
            (21, 9,  'AB-', 1, 'critical', 'Bone marrow patient critical.',        'pending',   'Nizam Institute',      2),
            (22, 14, 'O-',  2, 'critical', 'ICU patient, O- urgently needed!',     'pending',   'AIIMS Hyderabad',      1),
            (17, 4,  'B+',  1, 'normal',   'Hi, I need B+ blood for my treatment. Can you help?', 'accepted', 'Hinduja Hospital Mumbai', 5),
            (17, 10, 'B+',  1, 'urgent',   'Need B+ urgently for my operation.',   'pending',   'KEM Hospital Mumbai',  3),
            (23, 16, 'A-',  1, 'normal',   'Routine transfusion for sickle cell.', 'rejected',  'Sir Ganga Ram Delhi',  15),
            (24, 15, 'B-',  1, 'urgent',   'Dialysis patient needs B- this week.', 'expired',   'Global Hospitals Hyd', 20),
        ]
        for rec_id, don_id, bg, units, urgency, msg, status, hospital, days_ago in sample_requests:
            created = (base - timedelta(days=days_ago)).isoformat()
            conn.execute(
                'INSERT INTO requests(receiver_id,donor_id,blood_group,units,urgency,message,status,hospital,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                (rec_id, don_id, bg, units, urgency, msg, status, hospital, created, created)
            )
        # Update donation counts for completed requests
        completed_donors = {2: 2, 3: 1, 4: 1, 6: 1, 7: 1, 8: 1, 9: 2, 11: 1, 12: 1}
        for donor_id, extra_donations in completed_donors.items():
            conn.execute('UPDATE users SET donations=donations+? WHERE id=?', (extra_donations, donor_id))
        conn.commit()

        # Seed blood inventory
        inventory = [
            ('A+',200,'Apollo Blood Bank','Hyderabad'),('A-',45,'Apollo Blood Bank','Hyderabad'),
            ('B+',180,'AIIMS Blood Bank','Delhi'),('B-',30,'AIIMS Blood Bank','Delhi'),
            ('AB+',90,'KEM Hospital','Mumbai'),('AB-',15,'KEM Hospital','Mumbai'),
            ('O+',250,'Manipal Blood Bank','Bangalore'),('O-',40,'Manipal Blood Bank','Bangalore'),
            ('A+',150,'KIMS Blood Bank','Hyderabad'),('B+',120,'Fortis Blood Bank','Chennai'),
        ]
        conn.executemany(
            'INSERT INTO blood_inventory(blood_group,units_available,blood_bank,location) VALUES(?,?,?,?)',
            inventory
        )
        conn.commit()
        print('[LifeLink] Demo data seeded: users, camps, inventory.')

    base = datetime.now()
    sample_hospital_requests = [
        ('Apollo Hospital', 'O+', 4, 'Hyderabad', '+91 90000 10001', 0, 'pending'),
        ('AIIMS Delhi', 'B-', 2, 'Delhi', '+91 90000 10002', 1, 'pending'),
        ('KEM Hospital', 'AB+', 3, 'Mumbai', '+91 90000 10003', 2, 'pending'),
        ('Manipal Hospital', 'A-', 2, 'Bangalore', '+91 90000 10004', 3, 'pending'),
        ('Fortis Hospital', 'O-', 5, 'Chennai', '+91 90000 10005', 4, 'pending'),
        ('Yashoda Hospital', 'B+', 3, 'Hyderabad', '+91 90000 10006', 5, 'fulfilled'),
        ('Rainbow Children Hospital', 'A+', 2, 'Hyderabad', '+91 90000 10007', 0, 'pending'),
        ('Tata Memorial Hospital', 'AB-', 1, 'Mumbai', '+91 90000 10008', 1, 'pending'),
        ('St. John Medical College', 'O+', 6, 'Bangalore', '+91 90000 10009', 2, 'pending'),
        ('Sir Ganga Ram Hospital', 'A-', 2, 'Delhi', '+91 90000 10010', 2, 'pending'),
        ('Care Hospitals', 'B+', 4, 'Hyderabad', '+91 90000 10011', 3, 'pending'),
        ('Global Hospitals', 'B-', 2, 'Chennai', '+91 90000 10012', 3, 'pending'),
        ('Ruby Hall Clinic', 'O-', 3, 'Pune', '+91 90000 10013', 4, 'pending'),
        ('Narayana Health City', 'A+', 5, 'Bangalore', '+91 90000 10014', 4, 'pending'),
        ('Hinduja Hospital', 'AB+', 2, 'Mumbai', '+91 90000 10015', 5, 'pending'),
        ('Aster Medcity', 'O+', 4, 'Kochi', '+91 90000 10016', 5, 'pending'),
        ('Christian Medical College', 'B+', 3, 'Vellore', '+91 90000 10017', 6, 'pending'),
        ('Nizam Institute', 'AB-', 2, 'Hyderabad', '+91 90000 10018', 6, 'fulfilled'),
        ('JIPMER Hospital', 'A+', 3, 'Puducherry', '+91 90000 10019', 7, 'pending'),
        ('Sanjay Gandhi Hospital', 'O-', 2, 'Lucknow', '+91 90000 10020', 7, 'pending'),
        ('Medanta', 'B-', 4, 'Gurugram', '+91 90000 10021', 8, 'pending'),
        ('Max Super Speciality', 'A+', 2, 'Delhi', '+91 90000 10022', 8, 'fulfilled'),
        ('Lilavati Hospital', 'O+', 3, 'Mumbai', '+91 90000 10023', 9, 'pending'),
        ('Osmania General Hospital', 'B+', 5, 'Hyderabad', '+91 90000 10024', 9, 'pending'),
    ]
    inserted_hospital_requests = 0
    for hospital_name, blood_group, units_required, location, contact_number, days_ago, status in sample_hospital_requests:
        existing = conn.execute(
            '''SELECT id FROM hospital_requests
               WHERE hospital_name=? AND blood_group=? AND location=?''',
            (hospital_name, blood_group, location)
        ).fetchone()
        if existing:
            continue
        request_date = (base - timedelta(days=days_ago)).strftime('%Y-%m-%d %H:%M:%S')
        conn.execute(
            '''INSERT INTO hospital_requests
               (hospital_name, blood_group, units_required, location, contact_number, request_date, status)
               VALUES (?, ?, ?, ?, ?, ?, ?)''',
            (hospital_name, blood_group, units_required, location, contact_number, request_date, status)
        )
        inserted_hospital_requests += 1
    if inserted_hospital_requests:
        conn.commit()
        print(f'[LifeLink] Demo hospital requests seeded: {inserted_hospital_requests}')
    sync_demo_matching_donors(conn)
    sync_completed_requests_to_donation_records(conn)
    sync_missing_donation_history(conn)
    sync_demo_matching_requests(conn)
    sync_demo_ratings(conn)
    conn.commit()
    conn.close()

def notify(user_id, title, body, kind='info', db=None):
    close_after = db is None
    if db is None:
        db = get_db()
    db.execute('INSERT INTO notifications(user_id,title,body,kind) VALUES(?,?,?,?)',
               (user_id, title, body, kind))
    if close_after:
        db.commit(); db.close()

def expire_requests():
    """Auto-expire pending requests older than 48 hours."""
    db = get_db()
    cutoff = (datetime.now() - timedelta(hours=48)).isoformat()
    expired = db.execute(
        "SELECT * FROM requests WHERE status='pending' AND created_at < ?", (cutoff,)
    ).fetchall()
    for r in expired:
        db.execute("UPDATE requests SET status='expired' WHERE id=?", (r['id'],))
        notify(r['receiver_id'], '⏰ Request Expired',
               'Your blood request expired after 48 hours with no response.', 'warning', db=db)
    if expired:
        db.commit()
    db.close()

def login_required(f):
    @wraps(f)
    def wrapped(*a, **kw):
        if 'uid' not in session:
            flash('Please log in first.', 'warning')
            return redirect(url_for('login'))
        return f(*a, **kw)
    return wrapped

def admin_required(f):
    @wraps(f)
    def wrapped(*a, **kw):
        if 'uid' not in session or session.get('urole') != 'admin':
            flash('Admin access required.', 'danger')
            return redirect(url_for('dashboard'))
        return f(*a, **kw)
    return wrapped

def current_user():
    if 'uid' not in session:
        return None
    db = get_db()
    u = db.execute('SELECT * FROM users WHERE id=?', (session['uid'],)).fetchone()
    db.close()
    return u

def is_demo_user(user):
    return bool(user and normalize_email(user['email']).endswith('@demo.com'))

def demo_chat_reply_text(req, sender, other, latest_body):
    text = clean_text(latest_body).lower()
    sender_name = clean_text(sender['name']).split(' ')[0] if sender and clean_text(sender['name']) else 'there'
    hospital_name = clean_text(req['hospital']) or 'the hospital'
    if any(word in text for word in ['thank', 'thanks']):
        return f"You're welcome, {sender_name}. I have noted it and I will stay in touch here."
    if any(word in text for word in ['hello', 'hi', 'hey', 'hii']):
        return f"Hi {sender_name}, I saw your message. We can coordinate this {req['blood_group']} request here."
    if any(word in text for word in ['where', 'location', 'hospital']):
        return f"We can coordinate around {hospital_name}. Please keep your phone reachable."
    if any(word in text for word in ['when', 'time']):
        return "I am available and will coordinate the timing with you shortly."
    if user_can_donate(other):
        return f"I've accepted your request for {req['blood_group']}. Please share any update from {hospital_name}."
    return "Thank you for the update. I will stay available here if anything changes."

def maybe_add_demo_chat_reply(db, req, current_user_row, other_user_row):
    if not req or not current_user_row or not other_user_row or not is_demo_user(other_user_row):
        return False
    latest = db.execute(
        'SELECT id,sender_id,body FROM messages WHERE request_id=? ORDER BY id DESC LIMIT 1',
        (req['id'],)
    ).fetchone()
    if not latest or latest['sender_id'] != current_user_row['id']:
        return False
    reply = demo_chat_reply_text(req, current_user_row, other_user_row, latest['body'])
    if not reply:
        return False
    db.execute(
        'INSERT INTO messages(request_id,sender_id,body) VALUES(?,?,?)',
        (req['id'], other_user_row['id'], reply)
    )
    return True

@app.context_processor
def inject_role_helpers():
    return dict(
        is_admin=is_admin,
        user_can_donate=user_can_donate,
        user_can_request=user_can_request,
        user_role_labels=user_role_labels,
        user_role_summary=user_role_summary,
    )

@app.errorhandler(sqlite3.OperationalError)
def handle_sqlite_operational_error(err):
    if 'locked' in str(err).lower():
        flash('Database is busy right now. Please try again in a moment.', 'warning')
        return redirect(request.referrer or url_for('index'))
    raise err

# ── Routes ────────────────────────────────────────────────────────
@app.route('/')
def index():
    expire_requests()
    u = current_user()
    db = get_db()
    stats = dict(
        donors    = db.execute("SELECT COUNT(*) FROM users WHERE can_donate=1 AND is_active=1").fetchone()[0],
        receivers = db.execute("SELECT COUNT(*) FROM users WHERE can_request=1 AND is_active=1").fetchone()[0],
        requests  = db.execute("SELECT COUNT(*) FROM requests").fetchone()[0],
        saved     = db.execute("SELECT COUNT(*) FROM requests WHERE status IN ('accepted','completed')").fetchone()[0],
    )
    bg_counts = db.execute(
        "SELECT blood_group,COUNT(*) c FROM users WHERE can_donate=1 AND is_active=1 GROUP BY blood_group ORDER BY c DESC"
    ).fetchall()
    upcoming_camps = db.execute(
        "SELECT * FROM camps WHERE date >= date('now') ORDER BY date ASC LIMIT 3"
    ).fetchall()
    db.close()
    return render_template('index.html', user=u, stats=stats, bg_counts=bg_counts, camps=upcoming_camps)

@app.route('/register', methods=['GET','POST'])
def register():
    if request.method == 'POST':
        d = request.form
        can_donate = 1 if d.get('can_donate') else 0
        can_request = 1 if d.get('can_request') else 0
        if not (can_donate or can_request):
            flash('Please choose at least one way to use your account.', 'warning')
            return redirect(url_for('register'))
        name = clean_text(d.get('name'))
        email = normalize_email(d.get('email'))
        password = d.get('password', '')
        blood_group = d.get('blood_group', '')
        location = clean_text(d.get('location'))
        phone = clean_text(d.get('phone'))
        age = parse_optional_int(d.get('age'))
        weight = parse_optional_int(d.get('weight'))
        issue = account_input_issue(name, email, blood_group, location, phone, age, weight, can_donate, can_request, password=password)
        if issue:
            flash(issue, 'warning')
            return redirect(url_for('register'))
        db = get_db()
        if db.execute('SELECT id FROM users WHERE email=?', (email,)).fetchone():
            flash('Email already registered.', 'danger')
            db.close()
            return redirect(url_for('register'))
        legacy_role = 'donor' if can_donate else 'receiver'
        uid = db.execute(
            'INSERT INTO users(name,email,password,role,can_donate,can_request,blood_group,location,phone,age,weight,available) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
            (name, email, generate_password_hash(password),
             legacy_role, can_donate, can_request, blood_group, location,
             phone, age or 0, weight or 0, 1 if can_donate else 0)
        ).lastrowid
        db.commit(); db.close()
        notify(uid, 'Welcome to LifeLink! 🎉',
               f'Hi {name}! Your account is ready for {capability_summary(can_donate, can_request)} activities. Start saving lives today.', 'success')
        flash('Account created! Please log in.', 'success')
        return redirect(url_for('login'))
    return render_template('register.html')

@app.route('/login', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        email = normalize_email(request.form.get('email'))
        password = request.form.get('password', '')
        issue = login_input_issue(email, password)
        if issue:
            flash(issue, 'warning')
            return redirect(url_for('login'))
        db = get_db()
        u = db.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone()
        if u and check_password_hash(u['password'], password):
            if not u['is_active']:
                db.close()
                flash('Your account has been deactivated. Contact admin.', 'danger')
                return redirect(url_for('login'))
            u = ensure_user_donation_history(db, u)
            db.close()
            session.update(uid=u['id'], uname=u['name'], urole=u['role'])
            flash(f'Welcome back, {u["name"]}!', 'success')
            return redirect(url_for('dashboard'))
        db.close()
        flash('Invalid email or password.', 'danger')
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('Logged out successfully.', 'info')
    return redirect(url_for('index'))

@app.route('/dashboard')
@login_required
def dashboard():
    expire_requests()
    u = current_user()
    db = get_db()
    sync_demo_matching_donors(db)
    sync_demo_ratings(db)
    u = ensure_user_donation_history(db, u)
    if user_can_donate(u):
        sync_demo_matching_requests(db)
    sync_missing_donation_history(db)
    db.commit()
    u = db.execute('SELECT * FROM users WHERE id=?', (u['id'],)).fetchone()
    match_group = matched_donor_blood_group(u)
    hospital_match_group = matched_donor_blood_group(u, request.args.get('hospital_bg', ''))
    notifs = db.execute(
        'SELECT * FROM notifications WHERE user_id=? ORDER BY created_at DESC LIMIT 5', (u['id'],)
    ).fetchall()
    unread = db.execute(
        'SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0', (u['id'],)
    ).fetchone()[0]

    donor_activity = []
    receiver_activity = []
    for i in range(6, -1, -1):
        day = (datetime.now() - timedelta(days=i)).strftime('%Y-%m-%d')
        label = (datetime.now() - timedelta(days=i)).strftime('%a')
        donor_count = 0
        receiver_count = 0
        if user_can_donate(u):
            donor_count = db.execute(
                "SELECT COUNT(*) FROM requests WHERE donor_id=? AND DATE(created_at)=?", (u['id'], day)
            ).fetchone()[0]
        if user_can_request(u):
            receiver_count = db.execute(
                "SELECT COUNT(*) FROM requests WHERE receiver_id=? AND DATE(created_at)=?", (u['id'], day)
            ).fetchone()[0]
        donor_activity.append({'label': label, 'count': donor_count})
        receiver_activity.append({'label': label, 'count': receiver_count})
    donor_activity_total = sum(a['count'] for a in donor_activity)
    receiver_activity_total = sum(a['count'] for a in receiver_activity)

    extra = dict(
        all_reqs=[],
        pending=[],
        accepted=[],
        open_requests=[],
        hospital_matches=[],
        hospital_requests_total=0,
        latest_hospital_requests=[],
        sent=[],
        donors=[],
        donation_history=[],
        upcoming_camps=[],
        upcoming_camp_count=0,
        donor_empty_state=False,
    )
    badge = get_badge(u['donations'])
    days_wait = days_until_eligible(u['last_donation']) if user_can_donate(u) else 0
    msg_counts = {}
    latest_hospital_requests = db.execute(
        '''SELECT *
           FROM hospital_requests
           WHERE status='pending'
           ORDER BY request_date DESC
           LIMIT 5'''
    ).fetchall()
    extra.update(latest_hospital_requests=latest_hospital_requests)

    if user_can_donate(u):
        donor_rows = db.execute(
            '''SELECT r.*,u.name receiver_name,u.blood_group bg,u.location loc,u.phone ph, u.email remail
               FROM requests r JOIN users u ON r.receiver_id=u.id
               WHERE r.donor_id=? ORDER BY r.created_at DESC''', (u['id'],)
        ).fetchall()
        donation_history = get_donation_history(db, u['id'], limit=8)
        open_requests = db.execute(
            '''SELECT r.*,u.name receiver_name,u.blood_group bg,u.location loc,u.phone ph, u.email remail
               FROM requests r JOIN users u ON r.receiver_id=u.id
               WHERE r.status='pending' AND r.donor_id=? AND r.blood_group=?
               ORDER BY CASE r.urgency WHEN 'critical' THEN 0 WHEN 'urgent' THEN 1 ELSE 2 END, r.created_at ASC
               LIMIT 7''',
            (u['id'], match_group)
        ).fetchall()
        upcoming_camps = db.execute(
            "SELECT * FROM camps WHERE date >= date('now') ORDER BY date ASC LIMIT 3"
        ).fetchall()
        upcoming_camp_count = db.execute(
            "SELECT COUNT(*) FROM camps WHERE date >= date('now')"
        ).fetchone()[0]
        hospital_matches = db.execute(
            '''SELECT *
               FROM hospital_requests
               WHERE status='pending' AND blood_group=?
               ORDER BY request_date DESC
               LIMIT 6''',
            (hospital_match_group,)
        ).fetchall()
        hospital_requests_total = db.execute(
            "SELECT COUNT(*) FROM hospital_requests WHERE status='pending'"
        ).fetchone()[0]
        for row in donor_rows:
            cnt = db.execute(
                "SELECT COUNT(*) FROM messages WHERE request_id=? AND sender_id!=? AND is_read=0",
                (row['id'], u['id'])
            ).fetchone()[0]
            msg_counts[row['id']] = cnt
        extra.update(
            all_reqs=donor_rows,
            pending=[x for x in donor_rows if x['status'] == 'pending'],
            accepted=[x for x in donor_rows if x['status'] == 'accepted'],
            open_requests=open_requests,
            hospital_matches=hospital_matches,
            hospital_requests_total=hospital_requests_total,
            donation_history=donation_history,
            upcoming_camps=upcoming_camps,
            upcoming_camp_count=upcoming_camp_count,
            donor_empty_state=(len(donor_rows) == 0 and u['donations'] == 0 and donor_activity_total == 0),
        )

    if user_can_request(u):
        receiver_rows = db.execute(
            '''SELECT r.*,u.name donor_name,u.phone ph,u.location loc, u.avg_rating drating, u.donations ddonations
               FROM requests r JOIN users u ON r.donor_id=u.id
               WHERE r.receiver_id=? ORDER BY r.created_at DESC''', (u['id'],)
        ).fetchall()
        donors = db.execute(
            '''SELECT *
               FROM users
               WHERE can_donate=1 AND available=1 AND is_active=1 AND blood_group=? AND id!=?
               ORDER BY avg_rating DESC, donations DESC''',
            (match_group, u['id'])
        ).fetchall()
        for row in receiver_rows:
            cnt = db.execute(
                "SELECT COUNT(*) FROM messages WHERE request_id=? AND sender_id!=? AND is_read=0",
                (row['id'], u['id'])
            ).fetchone()[0]
            msg_counts[row['id']] = cnt
        extra.update(sent=receiver_rows, donors=donors)

    db.close()
    return render_template('dashboard.html', user=u, notifs=notifs, unread=unread,
                           donor_activity=donor_activity, receiver_activity=receiver_activity,
                           donor_activity_total=donor_activity_total,
                           receiver_activity_total=receiver_activity_total,
                           badge=badge, days_wait=days_wait, msg_counts=msg_counts,
                           match_group=match_group, hospital_match_group=hospital_match_group,
                           all_groups=ALL_GROUPS, **extra)

@app.route('/search', methods=['GET','POST'])
@login_required
def search():
    u = current_user()
    db = get_db()
    sync_demo_matching_donors(db)
    sync_demo_ratings(db)
    sync_missing_donation_history(db)
    db.commit()
    sloc, searched = '', False
    view = request.args.get('view', 'table')
    effective_bg = matched_donor_blood_group(u)

    if request.method == 'POST':
        sloc = clean_text(request.form.get('location',''))
        view = request.form.get('view','table')
        searched = True
    q, p = "SELECT * FROM users WHERE can_donate=1 AND available=1 AND is_active=1 AND id!=?", [u['id']]
    if effective_bg:
        q += ' AND blood_group=?'
        p.append(effective_bg)
    if sloc:
        q += ' AND LOWER(location) LIKE ?'
        p.append(f'%{sloc.lower()}%')
    q += ' ORDER BY avg_rating DESC, donations DESC'
    donors = db.execute(q, p).fetchall()

    # Attach badge to each donor
    donors_with_badges = [(d, get_badge(d['donations'])) for d in donors]
    db.close()
    return render_template('search.html', user=u, donors_with_badges=donors_with_badges,
                           sloc=sloc, searched=searched, view=view, effective_bg=effective_bg)

@app.route('/donor/<int:did>')
@login_required
def donor_profile(did):
    db = get_db()
    sync_demo_ratings(db)
    db.commit()
    donor = db.execute("SELECT * FROM users WHERE id=? AND can_donate=1 AND is_active=1", (did,)).fetchone()
    if not donor:
        flash('Donor not found.', 'danger')
        db.close()
        return redirect(url_for('search'))
    ratings = db.execute(
        '''SELECT r.*,u.name rname FROM ratings r
           JOIN users u ON r.receiver_id=u.id
           WHERE r.donor_id=? ORDER BY r.created_at DESC LIMIT 10''', (did,)
    ).fetchall()
    u = current_user()
    badge = get_badge(donor['donations'])
    db.close()
    return render_template('donor_profile.html', user=u, donor=donor, ratings=ratings, badge=badge,
                           days_wait=days_until_eligible(donor['last_donation']),
                           match_issue=donor_group_match_issue(u, donor))

@app.route('/request/<int:donor_id>', methods=['GET','POST'])
@login_required
def send_request(donor_id):
    u = current_user()
    if not user_can_request(u):
        flash('Enable receiver access in your profile before sending blood requests.', 'danger')
        return redirect(url_for('dashboard'))
    db = get_db()
    donor = db.execute("SELECT * FROM users WHERE id=? AND can_donate=1 AND is_active=1", (donor_id,)).fetchone()
    if not donor:
        flash('Donor not found.', 'danger')
        db.close()
        return redirect(url_for('search'))
    match_issue = donor_group_match_issue(u, donor)
    if match_issue:
        flash(match_issue, 'warning')
        db.close()
        return redirect(url_for('search'))
    issue = donor_readiness_issue(donor, require_available=True)
    if issue:
        flash(issue, 'warning')
        db.close()
        return redirect(url_for('search'))
    if request.method == 'POST':
        dup = db.execute(
            "SELECT id FROM requests WHERE receiver_id=? AND donor_id=? AND status='pending'",
            (u['id'], donor_id)
        ).fetchone()
        if dup:
            flash('You already have a pending request with this donor.', 'warning')
        else:
            expires = (datetime.now() + timedelta(hours=48)).isoformat()
            db.execute(
                'INSERT INTO requests(receiver_id,donor_id,blood_group,units,urgency,message,hospital,expires_at) VALUES(?,?,?,?,?,?,?,?)',
                (u['id'], donor_id, donor['blood_group'],
                 int(request.form.get('units',1)),
                 request.form.get('urgency','normal'),
                 request.form.get('message',''),
                 request.form.get('hospital',''),
                 expires)
            )
            db.commit()
            notify(donor_id, '🩸 New Blood Request',
                   f'{u["name"]} sent you a {request.form.get("urgency","normal")}-urgency blood request. Expires in 48hrs.', 'warning')
            flash('Blood request sent! The donor has 48 hours to respond.', 'success')
            db.close()
            return redirect(url_for('dashboard'))
    db.close()
    return render_template('send_request.html', user=u, donor=donor)

@app.route('/hospital_request', methods=['GET', 'POST'])
@login_required
def hospital_request():
    u = current_user()
    if request.method == 'POST':
        hospital_name = clean_text(request.form.get('hospital_name'))
        blood_group = request.form.get('blood_group', '')
        units_required = parse_optional_int(request.form.get('units_required'))
        location = clean_text(request.form.get('location'))
        contact_number = clean_text(request.form.get('contact_number'))

        if not hospital_name or len(hospital_name) < 2:
            flash('Please enter a valid hospital name.', 'warning')
            return redirect(url_for('hospital_request'))
        if blood_group not in ALL_GROUPS:
            flash('Please select a valid blood group.', 'warning')
            return redirect(url_for('hospital_request'))
        if units_required is None or units_required <= 0:
            flash('Please enter required units greater than 0.', 'warning')
            return redirect(url_for('hospital_request'))
        if not location or len(location) < 2:
            flash('Please enter a valid location.', 'warning')
            return redirect(url_for('hospital_request'))
        if not valid_phone(contact_number):
            flash('Please enter a valid contact number.', 'warning')
            return redirect(url_for('hospital_request'))

        db = get_db()
        db.execute(
            '''INSERT INTO hospital_requests
               (hospital_name, blood_group, units_required, location, contact_number, request_date, status)
               VALUES (?, ?, ?, ?, ?, ?, ?)''',
            (
                hospital_name,
                blood_group,
                units_required,
                location,
                contact_number,
                datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                'pending'
            )
        )
        db.commit()
        db.close()
        flash('Hospital blood request submitted successfully.', 'success')
        return redirect(url_for('hospital_requests'))

    return render_template('hospital_request.html', user=u, all_groups=ALL_GROUPS)

@app.route('/hospital_requests')
@login_required
def hospital_requests():
    u = current_user()
    db = get_db()
    query = '''SELECT *
               FROM hospital_requests'''
    clauses = []
    if not is_admin(u):
        clauses.append("status IN ('pending','accepted')")
    if clauses:
        query += ' WHERE ' + ' AND '.join(clauses)
    query += '''
               ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'accepted' THEN 1 WHEN 'fulfilled' THEN 2 ELSE 3 END,
                        request_date DESC
    '''
    requests_list = db.execute(query).fetchall()
    db.close()
    return render_template('hospital_requests.html', user=u, requests_list=requests_list)

@app.route('/hospital_request/respond/<int:rid>', methods=['POST'])
@login_required
def hospital_request_respond(rid):
    u = current_user()
    if not user_can_donate(u):
        flash('Only donor accounts can accept hospital blood requests.', 'warning')
        return redirect(url_for('hospital_requests'))
    issue = donor_readiness_issue(u, require_available=True)
    if issue:
        flash(issue, 'warning')
        return redirect(url_for('hospital_requests'))

    response_message = clean_text(request.form.get('response_message'))
    contact_number = clean_text(request.form.get('responder_contact')) or clean_text(u['phone'])
    if not valid_phone(contact_number):
        flash('Please add a valid contact number before accepting this request.', 'warning')
        return redirect(url_for('profile'))

    db = get_db()
    req = db.execute('SELECT * FROM hospital_requests WHERE id=?', (rid,)).fetchone()
    if not req:
        db.close()
        flash('Hospital request not found.', 'warning')
        return redirect(url_for('hospital_requests'))
    if req['status'] != 'pending':
        db.close()
        flash('This hospital request has already been handled.', 'warning')
        return redirect(url_for('hospital_requests'))

    db.execute(
        '''UPDATE hospital_requests
           SET status=?, responder_id=?, responder_name=?, responder_contact=?, response_message=?, responded_at=?
           WHERE id=?''',
        (
            'accepted',
            u['id'],
            u['name'],
            contact_number,
            response_message,
            datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            rid
        )
    )
    db.commit()
    db.close()
    flash('You accepted the hospital request and shared your contact information.', 'success')
    return redirect(url_for('hospital_requests'))

@app.route('/admin/hospital_request/<int:rid>/<status>', methods=['POST'])
@admin_required
def admin_hospital_request_status(rid, status):
    if status not in ('pending', 'accepted', 'fulfilled'):
        flash('Invalid hospital request status.', 'danger')
        return redirect(url_for('admin'))
    db = get_db()
    req = db.execute('SELECT * FROM hospital_requests WHERE id=?', (rid,)).fetchone()
    if not req:
        db.close()
        flash('Hospital request not found.', 'warning')
        return redirect(url_for('admin'))
    if status == 'pending':
        db.execute(
            '''UPDATE hospital_requests
               SET status=?, responder_id=NULL, responder_name='', responder_contact='',
                   response_message='', responded_at=NULL
               WHERE id=?''',
            (status, rid)
        )
    else:
        db.execute('UPDATE hospital_requests SET status=? WHERE id=?', (status, rid))
    db.commit()
    db.close()
    flash(f'Hospital request marked as {status}.', 'success')
    return redirect(url_for('admin'))

@app.route('/request/action/<int:rid>/<action>', methods=['POST'])
@login_required
def request_action(rid, action):
    u = current_user()
    db = get_db()
    req = db.execute('SELECT * FROM requests WHERE id=?', (rid,)).fetchone()
    if not req or req['donor_id'] != u['id']:
        flash('Unauthorized.', 'danger')
        db.close()
        return redirect(url_for('dashboard'))
    if action not in ('accept', 'reject'):
        flash('Invalid action.', 'danger')
        db.close()
        return redirect(url_for('dashboard'))
    if req['status'] != 'pending':
        flash('This request is no longer pending.', 'warning')
        db.close()
        return redirect(url_for('dashboard'))
    if action == 'accept':
        issue = donor_readiness_issue(u, require_available=True)
        if issue:
            flash(issue, 'warning')
            db.close()
            return redirect(url_for('dashboard'))
    status = 'accepted' if action == 'accept' else 'rejected'
    db.execute('UPDATE requests SET status=?,updated_at=? WHERE id=?',
               (status, datetime.now().isoformat(), rid))
    db.commit()
    msg = (f'{u["name"]} accepted your request! Contact them now at {u["phone"] or "check their profile"}.'
           if status == 'accepted' else f'{u["name"]} could not fulfil your request at this time.')
    notify(req['receiver_id'],
           '✅ Request Accepted!' if status=='accepted' else '❌ Request Declined',
           msg, 'success' if status=='accepted' else 'danger')
    db.close()
    flash(f'Request {status}.', 'success')
    return redirect(url_for('dashboard'))

@app.route('/complete/<int:rid>', methods=['POST'])
@login_required
def complete(rid):
    u = current_user()
    db = get_db()
    req = db.execute('SELECT * FROM requests WHERE id=?', (rid,)).fetchone()
    if not req or u['id'] not in (req['donor_id'], req['receiver_id']):
        flash('Unauthorized.', 'danger')
        db.close()
        return redirect(url_for('dashboard'))
    if req['status'] == 'completed':
        flash('This donation is already marked as completed.', 'info')
        db.close()
        return redirect(url_for('dashboard'))
    if req['status'] != 'accepted':
        flash('Only accepted requests can be marked as completed.', 'warning')
        db.close()
        return redirect(url_for('dashboard'))

    if req:
        completed_at = datetime.now().isoformat()
        record_donation(db, req['donor_id'], req['blood_group'], completed_at, req['hospital'])
        db.execute('UPDATE requests SET status=?,updated_at=? WHERE id=?',
                   ('completed', completed_at, rid))
        db.execute('UPDATE users SET donations=donations+1, last_donation=? WHERE id=?',
                   (completed_at, req['donor_id']))
        donor = db.execute('SELECT donations FROM users WHERE id=?', (req['donor_id'],)).fetchone()
        new_badge = get_badge(donor['donations'])
        db.commit()
        notify(req['receiver_id'], '🎉 Donation Complete!',
               'Donation recorded. Please rate your donor — your feedback matters!', 'success')
        notify(req['donor_id'], '🏆 Donation Recorded!',
               f'Thank you! You now have {donor["donations"]} donation(s).'
               + (f' You earned the {new_badge[0]} {new_badge[1]} badge!' if new_badge else ''), 'success')
    db.close()
    flash('Donation marked as complete!', 'success')
    return redirect(url_for('dashboard'))

@app.route('/rate/<int:rid>', methods=['GET','POST'])
@login_required
def rate(rid):
    u = current_user()
    db = get_db()
    req = db.execute('SELECT * FROM requests WHERE id=?', (rid,)).fetchone()
    if not req or req['receiver_id'] != u['id']:
        flash('Unauthorized.', 'danger'); db.close(); return redirect(url_for('dashboard'))
    if db.execute('SELECT id FROM ratings WHERE request_id=?', (rid,)).fetchone():
        flash('Already rated.', 'warning'); db.close(); return redirect(url_for('dashboard'))
    if request.method == 'POST':
        stars = int(request.form['stars'])
        feedback = request.form.get('feedback','')
        db.execute('INSERT INTO ratings(request_id,receiver_id,donor_id,stars,feedback) VALUES(?,?,?,?,?)',
                   (rid, u['id'], req['donor_id'], stars, feedback))
        avg = db.execute('SELECT AVG(stars) FROM ratings WHERE donor_id=?', (req['donor_id'],)).fetchone()[0]
        db.execute('UPDATE users SET avg_rating=? WHERE id=?', (round(avg,1), req['donor_id']))
        db.commit()
        notify(req['donor_id'], f'⭐ {stars}-star Rating Received',
               f'You got a {stars}/5 rating! "{feedback}"', 'info')
        flash('Thank you for your feedback!', 'success')
        db.close(); return redirect(url_for('dashboard'))
    donor = db.execute('SELECT * FROM users WHERE id=?', (req['donor_id'],)).fetchone()
    db.close()
    return render_template('rate.html', user=u, req=req, donor=donor)

# ── MESSAGES ─────────────────────────────────────────────────────
@app.route('/chat/<int:rid>', methods=['GET','POST'])
@login_required
def chat(rid):
    u = current_user()
    db = get_db()
    req = db.execute('SELECT * FROM requests WHERE id=?', (rid,)).fetchone()
    if not req or (req['donor_id'] != u['id'] and req['receiver_id'] != u['id']):
        flash('Unauthorized.', 'danger'); db.close(); return redirect(url_for('dashboard'))
    if req['status'] not in ('accepted', 'completed'):
        flash('Chat is only available after a request is accepted.', 'warning')
        db.close(); return redirect(url_for('dashboard'))
    other_id = req['donor_id'] if u['id'] == req['receiver_id'] else req['receiver_id']
    other = db.execute('SELECT * FROM users WHERE id=?', (other_id,)).fetchone()
    if request.method == 'POST':
        body = request.form.get('body','').strip()
        if body:
            db.execute('INSERT INTO messages(request_id,sender_id,body) VALUES(?,?,?)',
                       (rid, u['id'], body))
            maybe_add_demo_chat_reply(db, req, u, other)
            db.commit()
            notify(other_id, '💬 New Message', f'{u["name"]}: {body[:80]}', 'info')
        return redirect(url_for('chat', rid=rid))
    if maybe_add_demo_chat_reply(db, req, u, other):
        db.commit()
    # Mark messages as read
    db.execute("UPDATE messages SET is_read=1 WHERE request_id=? AND sender_id!=?", (rid, u['id']))
    db.commit()
    msgs = db.execute('SELECT m.*,u.name sname FROM messages m JOIN users u ON m.sender_id=u.id WHERE m.request_id=? ORDER BY m.created_at ASC', (rid,)).fetchall()
    db.close()
    return render_template('chat.html', user=u, req=req, msgs=msgs, other=other)

# ── SOS ──────────────────────────────────────────────────────────
@app.route('/sos', methods=['GET','POST'])
@login_required
def sos():
    u = current_user()
    db = get_db()
    if request.method == 'POST':
        bg  = request.form['blood_group']
        loc = request.form['location']
        msg = request.form.get('message','')
        db.execute('INSERT INTO sos_alerts(sender_id,blood_group,location,message) VALUES(?,?,?,?)',
                   (u['id'], bg, loc, msg))
        compat = COMPATIBLE.get(bg, [bg])
        matched = db.execute(
            f"SELECT id,name FROM users WHERE can_donate=1 AND available=1 AND is_active=1 AND id!=? "
            f"AND blood_group IN ({','.join('?'*len(compat))})",
            [u['id']] + compat
        ).fetchall()
        for d in matched:
            notify(d['id'], '🚨 SOS EMERGENCY ALERT',
                   f'URGENT: {u["name"]} needs {bg} blood in {loc}. {msg} — Respond NOW!', 'danger', db=db)
        db.commit(); db.close()
        flash(f'SOS alert sent to {len(matched)} matching donor(s)!', 'success')
        return redirect(url_for('dashboard'))
    recent_sos = db.execute(
        '''SELECT s.*,u.name sname,u.phone sphone FROM sos_alerts s
           JOIN users u ON s.sender_id=u.id
           WHERE s.is_resolved=0 ORDER BY s.created_at DESC LIMIT 5'''
    ).fetchall()
    db.close()
    return render_template('sos.html', user=u, all_groups=ALL_GROUPS, recent_sos=recent_sos)

@app.route('/sos/resolve/<int:sid>')
@login_required
def resolve_sos(sid):
    u = current_user()
    db = get_db()
    sos = db.execute('SELECT * FROM sos_alerts WHERE id=?', (sid,)).fetchone()
    if not sos or (not is_admin(u) and sos['sender_id'] != u['id']):
        db.close()
        flash('Unauthorized.', 'danger')
        return redirect(url_for('sos'))
    db.execute('UPDATE sos_alerts SET is_resolved=1 WHERE id=?', (sid,))
    db.commit(); db.close()
    flash('SOS marked as resolved.', 'success')
    return redirect(url_for('sos'))

# ── CAMPS ────────────────────────────────────────────────────────
@app.route('/camps')
@login_required
def camps():
    u = current_user()
    db = get_db()
    upcoming = db.execute(
        "SELECT c.*,u.name cby FROM camps c LEFT JOIN users u ON c.created_by=u.id WHERE c.date >= date('now') ORDER BY c.date ASC"
    ).fetchall()
    past = db.execute(
        "SELECT c.*,u.name cby FROM camps c LEFT JOIN users u ON c.created_by=u.id WHERE c.date < date('now') ORDER BY c.date DESC LIMIT 5"
    ).fetchall()
    my_regs = {r['camp_id'] for r in db.execute(
        'SELECT camp_id FROM camp_registrations WHERE user_id=?', (u['id'],)
    ).fetchall()}
    db.close()
    return render_template('camps.html', user=u, upcoming=upcoming, past=past, my_regs=my_regs)

@app.route('/camps/register/<int:cid>', methods=['POST'])
@login_required
def register_camp(cid):
    u = current_user()
    db = get_db()
    camp = db.execute('SELECT * FROM camps WHERE id=?', (cid,)).fetchone()
    reg_data = request.get_json(silent=True) or request.form
    wants_json = (
        request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        or 'application/json' in request.headers.get('Accept', '')
    )
    payload = None
    status_code = 200
    if not camp:
        payload = {'success': False, 'message': 'Camp not found.'}
        status_code = 404
        if not wants_json:
            flash('Camp not found.', 'danger')
    elif is_admin(u):
        payload = {'success': False, 'message': 'Admin accounts cannot register for donation camps.'}
        status_code = 403
        if not wants_json:
            flash('Admin accounts cannot register for donation camps.', 'warning')
    elif camp['slots_booked'] >= camp['slots_total']:
        payload = {'success': False, 'message': 'Camp is fully booked!'}
        status_code = 400
        if not wants_json:
            flash('Camp is fully booked!', 'warning')
    else:
        try:
            u, issue = prepare_camp_participant(db, u, reg_data, fallback_location=camp['location'])
            if issue:
                raise ValueError(issue)
            db.execute('INSERT INTO camp_registrations(camp_id,user_id) VALUES(?,?)', (cid, u['id']))
            db.execute('UPDATE camps SET slots_booked=slots_booked+1 WHERE id=?', (cid,))
            db.commit()
            camp = db.execute('SELECT * FROM camps WHERE id=?', (cid,)).fetchone()
            session['uname'] = u['name']
            session['urole'] = u['role']
            notify(u['id'], '✅ Camp Registration Confirmed',
                   f'You are registered for "{camp["title"]}" on {camp["date"]} at {camp["time"]}.', 'success')
            payload = {
                'success': True,
                'message': f'Registered for {camp["title"]}!',
                'camp_id': camp['id'],
                'title': camp['title'],
                'date': camp['date'],
                'time': camp['time'],
                'location': camp['location'],
                'slots_booked': camp['slots_booked'],
                'slots_total': camp['slots_total'],
            }
            if not wants_json:
                flash(f'Registered for {camp["title"]}!', 'success')
        except ValueError as exc:
            payload = {'success': False, 'message': str(exc)}
            status_code = 400
            if not wants_json:
                flash(str(exc), 'warning')
        except sqlite3.IntegrityError:
            db.rollback()
            camp = db.execute('SELECT * FROM camps WHERE id=?', (cid,)).fetchone()
            payload = {
                'success': False,
                'message': 'You are already registered for this camp.',
                'camp_id': cid,
                'slots_booked': camp['slots_booked'] if camp else 0,
                'slots_total': camp['slots_total'] if camp else 0,
            }
            status_code = 409
            if not wants_json:
                flash('You are already registered for this camp.', 'warning')
        except Exception as exc:
            db.rollback()
            payload = {'success': False, 'message': str(exc) or 'Could not complete registration right now.'}
            status_code = 500
            if not wants_json:
                flash(payload['message'], 'danger')
    db.close()
    if wants_json:
        return jsonify(payload), status_code
    return redirect(url_for('camps'))

@app.route('/camps/unregister/<int:cid>', methods=['POST'])
@login_required
def unregister_camp(cid):
    u = current_user()
    db = get_db()
    deleted = db.execute('DELETE FROM camp_registrations WHERE camp_id=? AND user_id=?', (cid, u['id'])).rowcount
    if deleted:
        db.execute(
            'UPDATE camps SET slots_booked=CASE WHEN slots_booked > 0 THEN slots_booked-1 ELSE 0 END WHERE id=?',
            (cid,)
        )
        flash('Unregistered from camp.', 'info')
    else:
        flash('You were not registered for this camp.', 'warning')
    db.commit(); db.close()
    return redirect(url_for('camps'))

@app.route('/camps/add', methods=['GET','POST'])
@login_required
def add_camp():
    u = current_user()
    if not (is_admin(u) or user_can_donate(u)):
        flash('Only admins and donors can create camps.', 'danger')
        return redirect(url_for('camps'))
    if request.method == 'POST':
        d = request.form
        db = get_db()
        db.execute(
            'INSERT INTO camps(title,organizer,location,address,date,time,description,blood_groups,slots_total,created_by) VALUES(?,?,?,?,?,?,?,?,?,?)',
            (d['title'], d['organizer'], d['location'], d.get('address',''),
             d['date'], d.get('time','9:00 AM'), d.get('description',''),
             d.get('blood_groups','All'), int(d.get('slots_total',50) or 50), u['id'])
        )
        db.commit(); db.close()
        flash('Blood camp added successfully!', 'success')
        return redirect(url_for('camps'))
    return render_template('add_camp.html', user=u, now=datetime.now().strftime('%Y-%m-%d'))

# ── INVENTORY ────────────────────────────────────────────────────
@app.route('/inventory')
@login_required
def inventory():
    u = current_user()
    db = get_db()
    inv = db.execute('SELECT * FROM blood_inventory ORDER BY location,blood_group').fetchall()
    # Group by location
    by_loc = {}
    for row in inv:
        loc = row['location']
        if loc not in by_loc:
            by_loc[loc] = []
        by_loc[loc].append(row)
    db.close()
    return render_template('inventory.html', user=u, by_loc=by_loc, all_groups=ALL_GROUPS)

@app.route('/inventory/update', methods=['POST'])
@login_required
def update_inventory():
    u = current_user()
    if not is_admin(u):
        flash('Admin access required.', 'danger')
        return redirect(url_for('inventory'))
    d = request.form
    db = get_db()
    db.execute(
        'INSERT OR REPLACE INTO blood_inventory(blood_group,units_available,blood_bank,location,updated_at,updated_by) VALUES(?,?,?,?,?,?)',
        (d['blood_group'], int(d['units']), d['blood_bank'], d['location'],
         datetime.now().isoformat(), u['id'])
    )
    db.commit(); db.close()
    flash('Inventory updated.', 'success')
    return redirect(url_for('inventory'))

# ── NOTIFICATIONS ────────────────────────────────────────────────
@app.route('/notifications')
@login_required
def notifications():
    u = current_user()
    db = get_db()
    db.execute('UPDATE notifications SET is_read=1 WHERE user_id=?', (u['id'],))
    db.commit()
    rows = db.execute('SELECT * FROM notifications WHERE user_id=? ORDER BY created_at DESC', (u['id'],)).fetchall()
    db.close()
    return render_template('notifications.html', user=u, notifs=rows)

# ── PROFILE ──────────────────────────────────────────────────────
@app.route('/profile', methods=['GET','POST'])
@login_required
def profile():
    u = current_user()
    db = get_db()
    if request.method != 'POST':
        sync_demo_ratings(db)
        u = ensure_user_donation_history(db, u)
        db.commit()
        u = db.execute('SELECT * FROM users WHERE id=?', (u['id'],)).fetchone()
    if request.method == 'POST':
        action = request.form.get('action','update')
        if action == 'change_password':
            old = request.form.get('old_password','')
            new = request.form.get('new_password','')
            if not check_password_hash(u['password'], old):
                flash('Current password is incorrect.', 'danger')
            elif len(new) < 6:
                flash('New password must be at least 6 characters.', 'danger')
            else:
                db.execute('UPDATE users SET password=? WHERE id=?', (generate_password_hash(new), u['id']))
                db.commit()
                flash('Password changed successfully.', 'success')
        else:
            d = request.form
            name = clean_text(d.get('name'))
            phone = clean_text(d.get('phone'))
            location = clean_text(d.get('location'))
            age = parse_optional_int(d.get('age'))
            weight = parse_optional_int(d.get('weight'))
            bio = clean_text(d.get('bio'))
            if is_admin(u):
                if not name or len(name) < 2 or not location or len(location) < 2:
                    db.close()
                    flash('Please enter complete profile information.', 'warning')
                    return redirect(url_for('profile'))
                db.execute(
                    'UPDATE users SET name=?,phone=?,location=?,age=?,weight=?,bio=? WHERE id=?',
                    (name, phone, location,
                     age or 0, weight or 0,
                     bio, u['id'])
                )
            else:
                can_donate = 1 if d.get('can_donate') else 0
                can_request = 1 if d.get('can_request') else 0
                if not (can_donate or can_request):
                    db.close()
                    flash('Keep at least one account mode enabled.', 'warning')
                    return redirect(url_for('profile'))
                issue = account_input_issue(name, normalize_email(u['email']), u['blood_group'], location, phone, age, weight, can_donate, can_request)
                if issue:
                    db.close()
                    flash(issue, 'warning')
                    return redirect(url_for('profile'))
                legacy_role = 'donor' if can_donate else 'receiver'
                db.execute(
                    'UPDATE users SET name=?,phone=?,location=?,age=?,weight=?,available=?,bio=?,role=?,can_donate=?,can_request=? WHERE id=?',
                    (name, phone, location,
                     age or 0, weight or 0,
                     1 if can_donate and d.get('available') else 0,
                     bio, legacy_role, can_donate, can_request, u['id'])
                )
            db.commit()
            session['uname'] = name
            if not is_admin(u):
                session['urole'] = legacy_role
            flash('Profile updated successfully.', 'success')
        db.close()
        return redirect(url_for('profile'))

    ratings = []
    timeline = []
    if user_can_donate(u):
        ratings = db.execute(
            '''SELECT r.*,u.name rname FROM ratings r
               JOIN users u ON r.receiver_id=u.id
               WHERE r.donor_id=? ORDER BY r.created_at DESC''', (u['id'],)
        ).fetchall()
        timeline = get_donation_history(db, u['id'], limit=10)
    badge = get_badge(u['donations'])

    receiver_stats = {}
    if user_can_request(u):
        sent_reqs = db.execute(
            '''SELECT r.*,u.name donor_name FROM requests r JOIN users u ON r.donor_id=u.id
               WHERE r.receiver_id=? ORDER BY r.created_at DESC''', (u['id'],)
        ).fetchall()
        receiver_stats = dict(
            sent=len(sent_reqs),
            accepted=len([r for r in sent_reqs if r['status']=='accepted']),
            completed=len([r for r in sent_reqs if r['status']=='completed']),
            pending=len([r for r in sent_reqs if r['status']=='pending']),
            rejected=len([r for r in sent_reqs if r['status']=='rejected']),
            recent=sent_reqs[:5],
        )

    global_stats = dict(
        total_donors   = db.execute("SELECT COUNT(*) FROM users WHERE can_donate=1 AND is_active=1").fetchone()[0],
        total_receivers= db.execute("SELECT COUNT(*) FROM users WHERE can_request=1 AND is_active=1").fetchone()[0],
        total_requests = db.execute("SELECT COUNT(*) FROM requests").fetchone()[0],
        total_camps    = db.execute("SELECT COUNT(*) FROM camps WHERE date >= date('now')").fetchone()[0],
        donors_available=db.execute("SELECT COUNT(*) FROM users WHERE can_donate=1 AND available=1 AND is_active=1").fetchone()[0],
    )

    db.close()
    return render_template('profile.html', user=u, ratings=ratings, timeline=timeline,
                           badge=badge, days_wait=days_until_eligible(u['last_donation']) if user_can_donate(u) else 0,
                           receiver_stats=receiver_stats, global_stats=global_stats)

@app.route('/toggle', methods=['POST'])
@login_required
def toggle():
    u = current_user()
    if not user_can_donate(u):
        flash('Enable donor access before changing donation availability.', 'warning')
        return redirect(url_for('profile'))
    db = get_db()
    db.execute('UPDATE users SET available=? WHERE id=?', (0 if u['available'] else 1, u['id']))
    db.commit(); db.close()
    flash('Availability status updated.', 'success')
    return redirect(url_for('profile'))

# ── ANALYTICS ────────────────────────────────────────────────────
@app.route('/analytics')
@login_required
def analytics():
    u = current_user()
    db = get_db()
    bg_dist     = db.execute("SELECT blood_group,COUNT(*) c FROM users WHERE can_donate=1 AND is_active=1 GROUP BY blood_group").fetchall()
    status_dist = db.execute("SELECT status,COUNT(*) c FROM requests GROUP BY status").fetchall()
    monthly     = db.execute(
        """SELECT strftime('%Y-%m',created_at) mo,COUNT(*) c
           FROM requests WHERE status IN('accepted','completed')
           GROUP BY mo ORDER BY mo DESC LIMIT 8"""
    ).fetchall()
    top = db.execute(
        "SELECT id,name,donations,avg_rating,blood_group,location FROM users WHERE can_donate=1 AND is_active=1 ORDER BY donations DESC LIMIT 10"
    ).fetchall()
    urgency_dist = db.execute("SELECT urgency,COUNT(*) c FROM requests GROUP BY urgency").fetchall()
    # Location heatmap data
    loc_data = db.execute(
        "SELECT location,COUNT(*) c FROM users WHERE can_donate=1 AND is_active=1 GROUP BY location ORDER BY c DESC LIMIT 8"
    ).fetchall()
    db.close()
    top_with_badges = [(d, get_badge(d['donations'])) for d in top]
    return render_template('analytics.html', user=u, bg_dist=bg_dist, status_dist=status_dist,
                           monthly=monthly, top_with_badges=top_with_badges,
                           urgency_dist=urgency_dist, loc_data=loc_data)

# ── CERTIFICATE ──────────────────────────────────────────────────
@app.route('/certificate/<int:did>')
@login_required
def certificate(did):
    db = get_db()
    donor = db.execute("SELECT * FROM users WHERE id=? AND can_donate=1", (did,)).fetchone()
    db.close()
    if not donor:
        flash('Donor not found.', 'danger')
        return redirect(url_for('dashboard'))
    u = current_user()
    badge = get_badge(donor['donations'])
    return render_template('certificate.html', user=u, donor=donor, badge=badge,
                           today=datetime.now().strftime('%B %d, %Y'))

# ── ADMIN ────────────────────────────────────────────────────────
@app.route('/admin')
@admin_required
def admin():
    u = current_user()
    db = get_db()
    users     = db.execute('SELECT * FROM users WHERE role != "admin" ORDER BY created_at DESC').fetchall()
    all_reqs  = db.execute(
        '''SELECT r.*,u1.name rname,u2.name dname FROM requests r
           JOIN users u1 ON r.receiver_id=u1.id
           JOIN users u2 ON r.donor_id=u2.id
           ORDER BY r.created_at DESC LIMIT 50'''
    ).fetchall()
    sos_list  = db.execute(
        '''SELECT s.*,u.name sname FROM sos_alerts s
           JOIN users u ON s.sender_id=u.id ORDER BY s.created_at DESC LIMIT 20'''
    ).fetchall()
    hospital_reqs = db.execute(
        '''SELECT *
           FROM hospital_requests
           ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'fulfilled' THEN 1 ELSE 2 END,
                    request_date DESC
           LIMIT 50'''
    ).fetchall()
    stats = dict(
        total_users   = db.execute("SELECT COUNT(*) FROM users WHERE role!='admin'").fetchone()[0],
        active_donors = db.execute("SELECT COUNT(*) FROM users WHERE can_donate=1 AND is_active=1").fetchone()[0],
        total_reqs    = db.execute("SELECT COUNT(*) FROM requests").fetchone()[0],
        completed     = db.execute("SELECT COUNT(*) FROM requests WHERE status='completed'").fetchone()[0],
        total_camps   = db.execute("SELECT COUNT(*) FROM camps").fetchone()[0],
        total_sos     = db.execute("SELECT COUNT(*) FROM sos_alerts").fetchone()[0],
        hospital_reqs = db.execute("SELECT COUNT(*) FROM hospital_requests").fetchone()[0],
    )
    db.close()
    return render_template('admin.html', user=u, users=users, all_reqs=all_reqs,
                           sos_list=sos_list, hospital_reqs=hospital_reqs, stats=stats)

@app.route('/admin/toggle_user/<int:uid>')
@admin_required
def admin_toggle_user(uid):
    db = get_db()
    user = db.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
    if user:
        db.execute('UPDATE users SET is_active=? WHERE id=?', (0 if user['is_active'] else 1, uid))
        db.commit()
        flash(f'User {"activated" if not user["is_active"] else "deactivated"}.', 'success')
    db.close()
    return redirect(url_for('admin'))

@app.route('/admin/delete_user/<int:uid>')
@admin_required
def admin_delete_user(uid):
    db = get_db()
    db.execute('DELETE FROM notifications WHERE user_id=?', (uid,))
    db.execute('DELETE FROM users WHERE id=?', (uid,))
    db.commit(); db.close()
    flash('User deleted.', 'success')
    return redirect(url_for('admin'))

# ── HEALTH CHECK ─────────────────────────────────────────────────
@app.route('/eligibility')
@login_required
def eligibility():
    u = current_user()
    return render_template('eligibility.html', user=u,
                           days_wait=days_until_eligible(u['last_donation']))

# ── APIS ─────────────────────────────────────────────────────────
@app.route('/api/unread')
@login_required
def api_unread():
    db = get_db()
    c = db.execute('SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0',
                   (session['uid'],)).fetchone()[0]
    db.close()
    return jsonify(count=c)

@app.route('/api/search_donors')
@login_required
def api_search_donors():
    q = request.args.get('q','').strip().lower()
    u = current_user()
    match_group = matched_donor_blood_group(u)
    db = get_db()
    donors = db.execute(
        '''SELECT id,name,blood_group,location,avg_rating,donations
           FROM users
           WHERE can_donate=1 AND available=1 AND is_active=1 AND id!=? AND blood_group=?
             AND (LOWER(name) LIKE ? OR LOWER(location) LIKE ?)
           LIMIT 10''',
        (u['id'], match_group, f'%{q}%', f'%{q}%')
    ).fetchall()
    db.close()
    return jsonify([dict(d) for d in donors])

if __name__ == '__main__':
    init_db()
    app.run(debug=True, port=5000)
