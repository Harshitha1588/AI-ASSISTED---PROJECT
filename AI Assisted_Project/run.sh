#!/bin/bash
echo ""
echo " ========================================="
echo "   LifeLink - Blood Donor Management"
echo " ========================================="
echo ""
echo " Installing requirements..."
pip install flask werkzeug
echo ""
echo " Starting server..."
echo " Open your browser at: http://localhost:5000"
echo ""
python app.py
