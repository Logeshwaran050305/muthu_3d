import os
import secrets

from flask import Flask, abort, jsonify, redirect, request, session, url_for
from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy

DEFAULT_BUSINESS_MAP_EMBED_URL = (
    "https://www.google.com/maps/embed?pb=!1m18!1m12!1m3!1d3923.6889670106925"
    "!2d78.1000050174438!3d10.446237399999996!2m3!1f0!2f0!3f0!3m2!1i1024!2i768"
    "!4f13.1!3m3!1m2!1s0x3baa0777dbb19a45%3A0x1be6f0ae249312ac"
    "!2zTXV0aHUgM0Qgd2hlZWwgYWxpZ25tZW50ICYgd2F0ZXIgd2FzaCAmIGFsbCBicmFuZCB0"
    "eXJlIPCfm7vwn5qa8J-MjfCfj43vuI8!5e0!3m2!1sen!2sin!4v1796323194440!5m2"
    "!1sen!2sin"
)
DEFAULT_BUSINESS_MAP_DIRECTIONS_URL = (
    "https://www.google.com/maps/dir/?api=1"
    "&destination=10.4462374%2C78.1021937"
    "&destination_place_id=ChIJRZqx23cHqjsRrBKTJK7w5hs"
)

db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = "admin.login"
login_manager.login_message_category = "error"


def _normalize_database_url(database_url):
    for scheme in ("postgres://", "postgresql://"):
        if database_url and database_url.startswith(scheme):
            return "postgresql+psycopg://" + database_url[len(scheme):]
    return database_url


def create_app(test_config=None):
    database_url = _normalize_database_url(os.environ.get("DATABASE_URL"))
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY"),
        SQLALCHEMY_DATABASE_URI=database_url,
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        BUSINESS_PHONE=os.environ.get("BUSINESS_PHONE", "7200693638"),
        BUSINESS_LOCATION=os.environ.get(
            "BUSINESS_LOCATION", "Vadamadhurai, Dindigul"
        ),
        ADMIN_RECOVERY_EMAIL=os.environ.get("ADMIN_RECOVERY_EMAIL", "").strip(),
        SMTP_HOST=os.environ.get("SMTP_HOST", "").strip(),
        SMTP_PORT=os.environ.get("SMTP_PORT", "587"),
        SMTP_USERNAME=os.environ.get("SMTP_USERNAME", "").strip(),
        SMTP_PASSWORD=os.environ.get("SMTP_PASSWORD", ""),
        SMTP_FROM_EMAIL=os.environ.get("SMTP_FROM_EMAIL", "").strip(),
        SMTP_USE_SSL=os.environ.get("SMTP_USE_SSL", "0"),
        RESEND_API_KEY=os.environ.get("RESEND_API_KEY", "").strip(),
        BREVO_API_KEY=os.environ.get("BREVO_API_KEY", "").strip(),
        BUSINESS_MAP_EMBED_URL=os.environ.get(
            "BUSINESS_MAP_EMBED_URL", DEFAULT_BUSINESS_MAP_EMBED_URL
        ),
        BUSINESS_MAP_DIRECTIONS_URL=os.environ.get(
            "BUSINESS_MAP_DIRECTIONS_URL", DEFAULT_BUSINESS_MAP_DIRECTIONS_URL
        ),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("FLASK_DEBUG") != "1",
        REMEMBER_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_SECURE=os.environ.get("FLASK_DEBUG") != "1",
    )
    if test_config:
        app.config.update(test_config)
    else:
        if not os.environ.get("SECRET_KEY"):
            raise RuntimeError("Set SECRET_KEY in the application environment before starting.")
        if not database_url:
            raise RuntimeError("Set DATABASE_URL to a PostgreSQL database before starting.")

    os.makedirs(app.instance_path, exist_ok=True)
    db.init_app(app)
    login_manager.init_app(app)

    @login_manager.unauthorized_handler
    def handle_unauthorized():
        if request.path.startswith("/admin/api/"):
            return jsonify({"error": "Your session has expired. Sign in again."}), 401
        return redirect(url_for("admin.login", next=request.url))

    from muthu.admin import admin_bp
    from muthu.public import public_bp

    app.register_blueprint(public_bp)
    app.register_blueprint(admin_bp, url_prefix="/admin")

    @app.context_processor
    def inject_template_values():
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from muthu.models import SiteSetting

        local_today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
        return {
            "current_year": local_today.year,
            "now_date": local_today.strftime("%A, %d %B %Y"),
            "csrf_token": session.setdefault("csrf_token", secrets.token_urlsafe(32)),
            "site_settings": {
                item.key: item.value
                for item in db.session.query(SiteSetting).all()
            },
        }

    @app.before_request
    def protect_admin_requests():
        if (
            request.path.startswith("/admin/")
            and request.method in {"POST", "PATCH", "PUT", "DELETE"}
            and request.endpoint != "admin.login"
        ):
            expected = session.get("csrf_token")
            supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
            if not expected or not supplied or not secrets.compare_digest(expected, supplied):
                abort(400, description="Your session token is missing or expired. Refresh and try again.")

    with app.app_context():
        from muthu import models  # noqa: F401

        db.create_all()
        _initialize_site()

    return app


def _initialize_site():
    from muthu.models import AdminUser, Service, SiteSetting

    defaults = {
        "business_phone": os.environ.get("BUSINESS_PHONE", "7200693638"),
        "business_location": os.environ.get(
            "BUSINESS_LOCATION", "Vadamadhurai, Dindigul"
        ),
        "business_map_embed_url": os.environ.get(
            "BUSINESS_MAP_EMBED_URL", DEFAULT_BUSINESS_MAP_EMBED_URL
        ),
        "business_map_directions_url": os.environ.get(
            "BUSINESS_MAP_DIRECTIONS_URL", DEFAULT_BUSINESS_MAP_DIRECTIONS_URL
        ),
    }
    for key, value in defaults.items():
        setting = db.session.get(SiteSetting, key)
        if setting is None:
            db.session.add(SiteSetting(key=key, value=value))
        elif (
            key == "business_map_embed_url"
            and "!2d78.0996187748!3d10.446237389683244" in setting.value
        ):
            setting.value = value

    if db.session.query(Service).count() == 0:
        services = [
            (
                "bike-washing",
                "Bike Washing",
                "A careful clean for everyday rides, from the bodywork to the wheels.",
                "photo-1558981806-ec527fa84c39",
                0,
            ),
            (
                "car-washing",
                "Car Washing",
                "A thorough exterior wash that leaves your car clean and ready for the road.",
                "photo-1503376780353-7e6692767b70",
                0,
            ),
            (
                "car-3d-wheel-alignment",
                "Car 3D Wheel Alignment",
                "Precision 3D measurement to help restore straight tracking and even tyre wear.",
                "photo-1486262715619-67b85e0b08d3",
                0,
            ),
            (
                "car-puncture",
                "Car Puncture",
                "Reliable puncture repair and tyre attention to help get you moving again.",
                "photo-1486262715619-67b85e0b08d3",
                0,
            ),
            (
                "bike-puncture",
                "Bike Puncture",
                "A practical, careful repair for bike tyres and tubes.",
                "photo-1558981806-ec527fa84c39",
                0,
            ),
        ]
        for slug, name, description, image_id, price in services:
            db.session.add(
                Service(
                    slug=slug,
                    name=name,
                    description=description,
                    image_url=f"https://images.unsplash.com/{image_id}?auto=format&fit=crop&w=1400&q=85",
                    base_price=price,
                    active=True,
                )
            )

    username = os.environ.get("ADMIN_USERNAME")
    password = os.environ.get("ADMIN_PASSWORD")
    if username and password and db.session.query(AdminUser).count() == 0:
        admin = AdminUser(username=username)
        admin.set_password(password)
        db.session.add(admin)

    db.session.commit()
