# LifeLink — Blood Donor & Receiver Management System

A full-stack web app built with **Python Flask + SQLite + Bootstrap 5 + Chart.js**

---

## ⚡ Quick Start (Windows)

### Step 1 — Check your folder structure
Make sure it looks exactly like this:
```
lifelink/
├── app.py              ← Flask backend
├── run.bat             ← Windows run script
├── run.sh              ← Mac/Linux run script
├── requirements.txt
└── templates/
    ├── base.html
    ├── index.html
    ├── dashboard.html
    └── ... (all .html files)
```

> ⚠️ **IMPORTANT:** `app.py` and the `templates/` folder MUST be in the same directory!

---

### Step 2 — Run the app

**Option A — Double-click** `run.bat` (Windows)

**Option B — Command Prompt / Terminal:**
```bash
cd path\to\lifelink
pip install flask werkzeug
python app.py
```

### Step 3 — Open browser
Go to: **http://localhost:5000**

---

## 🔑 Demo Accounts (password for all: `demo123`)

| Email | Role | Blood Group | Location |
|---|---|---|---|
| arjun@demo.com | Donor | O+ | Hyderabad |
| priya@demo.com | Donor | A+ | Mumbai |
| rahul@demo.com | Donor | B+ | Delhi |
| vikram@demo.com | Donor | O- | Bangalore |
| rohan@demo.com | Receiver | B+ | Hyderabad |
| ananya@demo.com | Receiver | O+ | Mumbai |

---

## 🌟 Features

- 🔐 Secure login/register with password hashing
- 👤 Donor & Receiver roles
- 🔍 Smart blood compatibility search
- 📋 Send / Accept / Reject / Complete requests
- 🚨 SOS Emergency broadcast to all matching donors
- 🔔 Real-time notifications
- ⭐ 5-star donor rating system
- 📊 Analytics dashboard with Chart.js
- 🏆 Donor leaderboard
- 🎓 Printable donation certificates

---

## ❓ Troubleshooting

**`TemplateNotFound: index.html`**
→ Your `templates/` folder is not next to `app.py`. Move them to the same folder.

**`ModuleNotFoundError: No module named 'flask'`**
→ Run: `pip install flask werkzeug`

**Port already in use**
→ Change port at bottom of `app.py`: `app.run(debug=True, port=5001)`
