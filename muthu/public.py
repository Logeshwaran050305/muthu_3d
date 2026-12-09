import os
import re
import secrets
import string
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from flask import (
    Blueprint,
    current_app,
    jsonify,
    render_template,
    request,
    send_from_directory,
)
from sqlalchemy import func, select

from muthu import db
from muthu.models import Booking, GalleryImage, Service, SiteSetting
from muthu.translations import (
    HOME_TRANSLATIONS,
    SERVICE_TANGLISH_PRONUNCIATION,
    SERVICE_TRANSLATIONS,
    TANGLISH_PRONUNCIATION,
)

public_bp = Blueprint("public", __name__)


@public_bp.get("/site-assets/<path:filename>")
def site_asset(filename):
    asset_directory = os.path.join(current_app.instance_path, "site-assets")
    response = send_from_directory(asset_directory, filename, max_age=3600)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@public_bp.get("/muthubg/muthubg.mp4")
def background_video():
    video_directory = os.path.join(current_app.root_path, os.pardir, "muthubg")
    response = send_from_directory(
        video_directory, "muthubg.mp4", conditional=True, max_age=3600
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def site_value(key):
    setting = db.session.get(SiteSetting, key)
    if setting:
        return setting.value
    return current_app.config.get(key.upper(), "")


def booking_reference():
    alphabet = string.ascii_uppercase + string.digits
    while True:
        reference = "MWA-" + "".join(secrets.choice(alphabet) for _ in range(8))
        if db.session.scalar(
            select(Booking.id).where(Booking.booking_id == reference)
        ) is None:
            return reference


def normalized_phone(phone):
    return re.sub(r"\D", "", phone)


def valid_phone(phone):
    digits = normalized_phone(phone)
    return (
        bool(phone)
        and len(phone) <= 30
        and bool(re.fullmatch(r"\+?[\d()\s-]+", phone))
        and 7 <= len(digits) <= 15
    )


def phone_lookup_variants(phone):
    digits = normalized_phone(phone)
    variants = {digits}
    if len(digits) == 10:
        variants.update({"91" + digits, "0" + digits})
    elif len(digits) == 12 and digits.startswith("91"):
        variants.update({digits[2:], "0" + digits[2:]})
    elif len(digits) == 11 and digits.startswith("0"):
        variants.update({digits[1:], "91" + digits[1:]})
    return variants


@public_bp.get("/")
def home():
    services = db.session.scalars(
        select(Service).where(Service.active.is_(True)).order_by(Service.id)
    ).all()
    language = request.args.get("lang", "en")
    if language not in HOME_TRANSLATIONS:
        language = "en"
    copy = HOME_TRANSLATIONS[language]
    pronunciation = TANGLISH_PRONUNCIATION if language == "ta" else {}
    service_copy = SERVICE_TRANSLATIONS.get(language, {})
    service_pronunciation = (
        SERVICE_TANGLISH_PRONUNCIATION if language == "ta" else {}
    )
    localized_services = []
    for service in services:
        name, description = service_copy.get(
            service.slug, (service.name, service.description)
        )
        spoken_name, spoken_description = service_pronunciation.get(
            service.slug, ("", "")
        )
        localized_services.append(
            {
                "service": service,
                "name": name,
                "description": description,
                "pronunciation_name": spoken_name,
                "pronunciation_description": spoken_description,
            }
        )
    location = site_value("business_location")
    map_embed_url = site_value("business_map_embed_url")
    gallery_images = db.session.scalars(
        select(GalleryImage).order_by(GalleryImage.position)
    ).all()
    if gallery_images:
        gallery_urls = [image.image_url for image in gallery_images]
    elif site_value("workshop_gallery_configured") == "1":
        gallery_urls = []
    else:
        gallery_urls = [
            site_value("workshop_image_1")
            or "https://images.unsplash.com/photo-1486262715619-67b85e0b08d3?auto=format&fit=crop&w=1500&q=85",
            site_value("workshop_image_2")
            or "https://images.unsplash.com/photo-1558981806-ec527fa84c39?auto=format&fit=crop&w=900&q=85",
            site_value("workshop_image_3")
            or "https://images.unsplash.com/photo-1503376780353-7e6692767b70?auto=format&fit=crop&w=900&q=85",
        ]
    return render_template(
        "home.html",
        services=localized_services,
        gallery_images=gallery_urls,
        language=language,
        language_tag={"en": "en-IN", "ta": "ta-IN", "kn": "kn-IN"}[language],
        copy=copy,
        pronunciation=pronunciation,
        phone=site_value("business_phone"),
        location=location,
        map_embed_url=map_embed_url,
        map_directions_url=site_value("business_map_directions_url"),
    )


@public_bp.get("/track")
def track():
    return render_template("tracking.html")


@public_bp.post("/api/bookings/track")
def track_bookings():
    data = request.get_json(silent=True) or {}
    phone = str(data.get("phone", "")).strip()
    if not valid_phone(phone):
        return jsonify({"error": "Enter the phone number used for your booking."}), 422

    normalized_column = Booking.phone
    for character in (" ", "-", "+", "(", ")"):
        normalized_column = func.replace(normalized_column, character, "")
    bookings = db.session.scalars(
        select(Booking)
        .where(normalized_column.in_(phone_lookup_variants(phone)))
        .order_by(Booking.created_at.desc())
        .limit(10)
    ).all()
    response = jsonify(
        {
            "bookings": [
                {
                    "booking_id": item.booking_id,
                    "service": item.service.name,
                    "date": item.booking_date.isoformat(),
                    "time": item.booking_time.strftime("%H:%M"),
                    "status": item.status,
                    "amount": (
                        float(item.amount) if item.amount and item.amount > 0 else None
                    ),
                }
                for item in bookings
            ]
        }
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@public_bp.get("/book")
def book():
    services = db.session.scalars(
        select(Service).where(Service.active.is_(True)).order_by(Service.id)
    ).all()
    selected = request.args.get("service", "")
    return render_template(
        "booking.html",
        services=services,
        selected=selected,
        selected_service=next(
            (service for service in services if service.slug == selected), None
        ),
        phone=site_value("business_phone"),
    )


@public_bp.post("/api/bookings")
def create_booking():
    data = request.get_json(silent=True) or {}
    phone = str(data.get("phone", "")).strip()
    service_slug = str(data.get("service", "")).strip()
    date_text = str(data.get("date", "")).strip()
    time_text = str(data.get("time", "")).strip()
    vehicle_model = str(data.get("vehicle_model", "")).strip()
    notes = str(data.get("notes", "")).strip()
    errors = {}

    if not valid_phone(phone):
        errors["phone"] = "Enter a valid phone number so we can confirm your visit."
    try:
        booking_date = date.fromisoformat(date_text)
        if booking_date < datetime.now(ZoneInfo("Asia/Kolkata")).date():
            errors["date"] = "Choose today or a future date."
    except ValueError:
        booking_date = None
        errors["date"] = "Choose a valid booking date."
    try:
        booking_time = datetime.strptime(time_text, "%H:%M").time()
    except ValueError:
        booking_time = None
        errors["time"] = "Choose a valid booking time."

    service = db.session.scalar(
        select(Service).where(Service.slug == service_slug, Service.active.is_(True))
    )
    if service is None:
        errors["service"] = "Choose one of the available services."
    if len(vehicle_model) > 120:
        errors["vehicle_model"] = "Vehicle model must be 120 characters or fewer."
    if len(notes) > 1000:
        errors["notes"] = "Notes must be 1,000 characters or fewer."
    if errors:
        return jsonify({"errors": errors}), 422

    booking = Booking(
        booking_id=booking_reference(),
        phone=phone,
        service=service,
        booking_date=booking_date,
        booking_time=booking_time,
        vehicle_model=vehicle_model or None,
        notes=notes or None,
        amount=Decimal(service.base_price),
        status="pending",
    )
    db.session.add(booking)
    db.session.commit()
    return jsonify(
        {
            "booking_id": booking.booking_id,
            "service": service.name,
            "date": booking.booking_date.isoformat(),
            "time": booking.booking_time.strftime("%H:%M"),
        }
    ), 201
