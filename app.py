"""
AgriCopilot - Main Flask Application
Agriculture Decision Support System with AI-powered crop disease detection.
"""

import os
import json
import logging
import traceback
from datetime import datetime, timezone
from functools import wraps

from flask import (
    Flask, request, jsonify, render_template,
    send_file, abort, make_response
)
from flask_sqlalchemy import SQLAlchemy
from dotenv import load_dotenv
import io

# ── Load Environment ──────────────────────────────────────────────────────────
load_dotenv()

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("agricopilot")

# ── Flask App Factory ─────────────────────────────────────────────────────────
app = Flask(__name__, static_folder="static", template_folder="templates")
app.config["SECRET_KEY"] = os.getenv("FLASK_SECRET_KEY", "dev-secret-key-change-me")
app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv("DATABASE_URL", "sqlite:///agricopilot.db")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB max upload

# ── Database ──────────────────────────────────────────────────────────────────
from models import db, ScanRecord
db.init_app(app)

# ── Services ──────────────────────────────────────────────────────────────────
from ai_service import analyze_crop_image, get_demo_diagnosis, initialize_gemini, chat_with_agronomist
from weather_service import fetch_weather_forecast
from pdf_service import generate_farm_health_passport

# Initialize Gemini (best-effort; demo mode if key missing)
_gemini_available = False
try:
    initialize_gemini()
    _gemini_available = True
    logger.info("✅ Gemini AI ready.")
except ValueError as e:
    logger.warning(f"⚠️  Gemini not available: {e}. Using demo mode.")

# ── Helper Decorators ─────────────────────────────────────────────────────────
def handle_errors(f):
    """Centralized API error handler."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        try:
            return f(*args, **kwargs)
        except ValueError as e:
            logger.warning(f"Validation error in {f.__name__}: {e}")
            return jsonify({"error": str(e), "type": "validation_error"}), 400
        except ConnectionError as e:
            logger.error(f"Connection error in {f.__name__}: {e}")
            return jsonify({"error": str(e), "type": "connection_error"}), 503
        except Exception as e:
            logger.error(f"Unhandled error in {f.__name__}: {traceback.format_exc()}")
            return jsonify({"error": "An internal server error occurred.", "type": "server_error"}), 500
    return wrapper


def build_execution_plan(diagnosis: dict, weather: dict) -> str:
    """Merge AI diagnosis with weather context into a farmer-friendly execution plan."""
    disease = diagnosis.get("disease_name", "Unknown Disease")
    severity = diagnosis.get("severity_score", 0)
    spray_status = weather.get("spray_status", "Unknown")
    reason = weather.get("status_reason", "")
    treatment = diagnosis.get("treatment_advice", "")
    temp = weather.get("temperature_c", "N/A")
    humidity = weather.get("humidity_pct", "N/A")

    if severity <= 20:
        sev_label = "negligible"
    elif severity <= 40:
        sev_label = "mild"
    elif severity <= 60:
        sev_label = "moderate"
    elif severity <= 80:
        sev_label = "severe"
    else:
        sev_label = "critical"

    if spray_status == "GREEN":
        timing = "CONDITIONS ARE IDEAL FOR TREATMENT NOW. Proceed with fungicide/pesticide application immediately."
    elif spray_status == "YELLOW":
        timing = "SPRAY WITH CAUTION. Consider waiting for improved conditions before applying chemicals."
    else:
        timing = "DO NOT SPRAY TODAY. Rain or high winds detected — wait for GREEN conditions to avoid chemical runoff and drift."

    plan = (
        f"FIELD DIAGNOSIS: {disease} detected with {sev_label} severity (score: {severity}/100). "
        f"Current field conditions — Temperature: {temp}°C, Humidity: {humidity}%. "
        f"SPRAY ADVISORY: {reason}. "
        f"{timing} "
        f"TREATMENT PROTOCOL: {treatment}"
    )
    return plan

# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    """Main scan interface."""
    return render_template("index.html", gemini_available=_gemini_available)


@app.route("/history")
def history():
    """Map-based scan history viewer."""
    scan_count = db.session.query(ScanRecord).count()
    return render_template("history.html", scan_count=scan_count)


@app.route("/analyze", methods=["POST"])
@handle_errors
def analyze():
    """Main analysis endpoint."""
    if "image" not in request.files:
        raise ValueError("No image file provided. Include 'image' in form data.")

    image_file = request.files["image"]
    if image_file.filename == "":
        raise ValueError("No image file selected.")

    allowed_mimes = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/bmp"}
    if image_file.mimetype and image_file.mimetype.lower() not in allowed_mimes:
        raise ValueError(f"Unsupported image type: {image_file.mimetype}. Use JPEG, PNG, or WebP.")

    image_bytes = image_file.read()
    if len(image_bytes) < 1024:
        raise ValueError("Image file appears to be empty or too small.")

    lat = request.form.get("lat")
    lon = request.form.get("lon")
    scan_mode = request.form.get("mode", "field")

    lat_f = float(lat) if lat else None
    lon_f = float(lon) if lon else None

    if lat_f is not None and (lat_f < -90 or lat_f > 90):
        raise ValueError("Latitude must be between -90 and 90.")
    if lon_f is not None and (lon_f < -180 or lon_f > 180):
        raise ValueError("Longitude must be between -180 and 180.")

    logger.info(f"Analysis request: mode={scan_mode}, image={image_file.filename}, gps=({lat_f},{lon_f})")

    if _gemini_available:
        diagnosis = analyze_crop_image(image_bytes, image_file.mimetype or "image/jpeg", mode=scan_mode)
        logger.info(f"Gemini diagnosis: {diagnosis.get('disease_name')}")
    else:
        diagnosis = get_demo_diagnosis()

    weather = {}
    if lat_f is not None and lon_f is not None:
        try:
            weather = fetch_weather_forecast(lat_f, lon_f)
        except Exception as e:
            logger.warning(f"Weather fetch failed: {e}")
            weather = {
                "spray_status": "Unknown",
                "status_color": "#6B7280",
                "status_reason": f"Weather unavailable: {e}",
            }
    else:
        weather = {
            "spray_status": "Unknown",
            "status_color": "#6B7280",
            "status_reason": "GPS coordinates not provided — spray advisory unavailable.",
        }

    execution_plan = build_execution_plan(diagnosis, weather)

    record = ScanRecord(
        timestamp=datetime.now(timezone.utc),
        latitude=lat_f,
        longitude=lon_f,
        disease_name=diagnosis["disease_name"],
        severity_score=diagnosis["severity_score"],
        symptoms=json.dumps(diagnosis.get("symptoms", [])),
        treatment_advice=diagnosis.get("treatment_advice", ""),
        weather_summary=json.dumps(weather),
        spray_status=weather.get("spray_status", "Unknown"),
        execution_plan=execution_plan,
        image_filename=image_file.filename,
    )
    db.session.add(record)
    db.session.commit()

    response_data = {
        "success": True,
        "scan_id": record.id,
        "diagnosis": {
            "disease_name": diagnosis["disease_name"],
            "severity_score": diagnosis["severity_score"],
            "symptoms": diagnosis.get("symptoms", []),
            "treatment_advice": diagnosis.get("treatment_advice", ""),
            "confidence_level": diagnosis.get("confidence_level", "Unknown"),
            "affected_crop_part": diagnosis.get("affected_crop_part", "Unknown"),
        },
        "weather": {
            "spray_status": weather.get("spray_status", "Unknown"),
            "status_color": weather.get("status_color", "#6B7280"),
            "status_reason": weather.get("status_reason", ""),
            "temperature_c": weather.get("temperature_c"),
            "humidity_pct": weather.get("humidity_pct"),
            "max_rain_prob_pct": weather.get("max_rain_prob_pct"),
            "max_wind_kmh": weather.get("max_wind_kmh"),
            "location_name": weather.get("location_name", ""),
        },
        "execution_plan": execution_plan,
        "demo_mode": not _gemini_available,
    }

    return jsonify(response_data), 200

@app.route("/api/chat", methods=["POST"])
def chat_api():
    """Handles Agronomist Chatbot messages."""
    data = request.json
    user_message = data.get("message", "")
    if not user_message:
        return jsonify({"error": "Message is required"}), 400
        
    if _gemini_available:
        reply = chat_with_agronomist(user_message)
    else:
        reply = "Demo mode: Ensure your Gemini API key is set in the .env file to chat with the Agronomist."
        
    return jsonify({"reply": reply})

@app.route("/api/scans", methods=["GET"])
@handle_errors
def api_scans():
    """Return all scan records as JSON (for map display)."""
    limit = min(int(request.args.get("limit", 500)), 1000)
    records = db.session.query(ScanRecord).order_by(ScanRecord.timestamp.desc()).limit(limit).all()
    return jsonify({
        "count": len(records),
        "scans": [r.to_dict() for r in records]
    })

@app.route("/api/scan/<int:scan_id>", methods=["GET"])
@handle_errors
def api_scan_detail(scan_id: int):
    record = db.session.get(ScanRecord, scan_id)
    if not record: abort(404)
    return jsonify(record.to_dict())

@app.route("/report/<int:scan_id>", methods=["GET"])
@handle_errors
def download_report(scan_id: int):
    record = db.session.get(ScanRecord, scan_id)
    if not record: abort(404)
    pdf_bytes = generate_farm_health_passport(record.to_dict())
    filename = f"FarmHealthPassport_Scan{scan_id:04d}_{datetime.utcnow().strftime('%Y%m%d')}.pdf"
    response = make_response(pdf_bytes)
    response.headers["Content-Type"] = "application/pdf"
    response.headers["Content-Disposition"] = f"attachment; filename={filename}"
    response.headers["Content-Length"] = len(pdf_bytes)
    return response

@app.route("/manifest.json")
def manifest(): return app.send_static_file("manifest.json")

@app.route("/sw.js")
def service_worker():
    response = make_response(app.send_static_file("sw.js"))
    response.headers["Content-Type"] = "application/javascript"
    response.headers["Service-Worker-Allowed"] = "/"
    return response

@app.errorhandler(404)
def not_found(e):
    if request.path.startswith("/api/"): return jsonify({"error": "Resource not found."}), 404
    return render_template("index.html"), 404

@app.errorhandler(413)
def too_large(e): return jsonify({"error": "File too large. Maximum size is 16 MB."}), 413

@app.errorhandler(405)
def method_not_allowed(e): return jsonify({"error": "Method not allowed."}), 405

def create_tables():
    with app.app_context():
        db.create_all()
        logger.info("✅ Database tables initialized.")

if __name__ == "__main__":
    create_tables()
    port = int(os.getenv("PORT", 5000))
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    logger.info(f"🌿 AgriCopilot starting on http://localhost:{port}")
    app.run(host="0.0.0.0", port=port, debug=debug)