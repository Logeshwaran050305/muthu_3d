import csv
import io
import json
import os
import re
import secrets
import smtplib
import ssl
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from email.message import EmailMessage
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

from flask import (
    Blueprint,
    current_app,
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func, or_, select

from muthu import db
from muthu.models import (
    AdminPasswordReset,
    AdminUser,
    Booking,
    Expense,
    GalleryImage,
    Income,
    Service,
    SiteSetting,
)

admin_bp = Blueprint("admin", __name__)
VALID_STATUSES = {"pending", "confirmed", "completed", "cancelled"}
MAX_SITE_IMAGE_SIZE = 5 * 1024 * 1024
PASSWORD_RESET_CODE_TTL = timedelta(minutes=10)
PASSWORD_RESET_RESEND_COOLDOWN = timedelta(minutes=1)
PASSWORD_RESET_MAX_ATTEMPTS = 5


def month_bounds(year, month):
    start = date(year, month, 1)
    end = date(year + (month == 12), 1 if month == 12 else month + 1, 1)
    return start, end


def utc_boundary(day):
    return datetime.combine(day, datetime.min.time(), ZoneInfo("Asia/Kolkata")).astimezone(
        timezone.utc
    )


def income_for_period(start, end):
    return db.session.scalar(
        select(func.coalesce(func.sum(Income.amount), 0)).where(
            Income.received_at >= utc_boundary(start),
            Income.received_at < utc_boundary(end),
        )
    ) or Decimal("0")


def income_for_booking_period(start, end):
    return db.session.scalar(
        select(func.coalesce(func.sum(Income.amount), 0))
        .join(Booking, Income.booking_id == Booking.id)
        .where(Booking.booking_date >= start, Booking.booking_date < end)
    ) or Decimal("0")


def report_years(today):
    date_columns = (Booking.booking_date, Expense.expense_date)
    activity_years = []
    for column in date_columns:
        earliest = db.session.scalar(select(func.min(column)))
        latest = db.session.scalar(select(func.max(column)))
        if earliest is not None:
            activity_years.append(earliest.year)
        if latest is not None:
            activity_years.append(latest.year)

    first_year = min([2000, *activity_years])
    last_year = max([2100, today.year + 1, *activity_years])
    return range(last_year, first_year - 1, -1)


def expenses_for_period(start, end):
    return db.session.scalar(
        select(func.coalesce(func.sum(Expense.amount), 0)).where(
            Expense.expense_date >= start, Expense.expense_date < end
        )
    ) or Decimal("0")


def _make_report_table(rows, widths):
    table = Table(rows, colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#567c84")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#ccd4d5")),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (-1, 1), (-1, -1), "RIGHT"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f7f7")]),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return table


def _utc_datetime(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _post_json_email(url, headers, payload):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            if response.status >= 400:
                raise RuntimeError(f"Email API returned HTTP {response.status}.")
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"Email API returned HTTP {error.code}.") from error
    except urllib.error.URLError as error:
        raise RuntimeError(f"Email API request failed: {error.reason}") from error


def _send_admin_recovery_email(recipient, code):
    subject = "Muthu workshop admin password reset"
    text_body = (
        f"Your password reset code is {code}. "
        "It expires in 10 minutes. If you did not request this, ignore this email."
    )
    sender = current_app.config.get("SMTP_FROM_EMAIL", "").strip()

    resend_api_key = current_app.config.get("RESEND_API_KEY", "").strip()
    if resend_api_key:
        _post_json_email(
            "https://api.resend.com/emails",
            {
                "Authorization": f"Bearer {resend_api_key}",
                "Content-Type": "application/json",
            },
            {
                "from": sender or "Muthu Admin <onboarding@resend.dev>",
                "to": [recipient],
                "subject": subject,
                "text": text_body,
            },
        )
        return

    brevo_api_key = current_app.config.get("BREVO_API_KEY", "").strip()
    if brevo_api_key:
        _post_json_email(
            "https://api.brevo.com/v3/smtp/email",
            {
                "api-key": brevo_api_key,
                "Content-Type": "application/json",
            },
            {
                "sender": {"email": sender or recipient},
                "to": [{"email": recipient}],
                "subject": subject,
                "textContent": text_body,
            },
        )
        return

    host = current_app.config.get("SMTP_HOST", "").strip()
    if not host or not sender:
        raise RuntimeError(
            "Set SMTP_HOST and SMTP_FROM_EMAIL (or RESEND_API_KEY / BREVO_API_KEY) to enable password recovery."
        )

    try:
        port = int(current_app.config.get("SMTP_PORT", "587"))
    except (TypeError, ValueError) as error:
        raise RuntimeError("SMTP_PORT must be a valid port number.") from error

    username = current_app.config.get("SMTP_USERNAME", "").strip()
    password = current_app.config.get("SMTP_PASSWORD", "")
    if bool(username) != bool(password):
        raise RuntimeError("Set both SMTP_USERNAME and SMTP_PASSWORD, or leave both blank.")

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = recipient
    message.set_content(text_body)

    use_ssl = str(current_app.config.get("SMTP_USE_SSL", "0")).lower() in {
        "1",
        "true",
        "yes",
    }
    context = ssl.create_default_context()
    if use_ssl:
        connection = smtplib.SMTP_SSL(host, port, timeout=10, context=context)
    else:
        connection = smtplib.SMTP(host, port, timeout=10)

    with connection as client:
        if not use_ssl:
            client.ehlo()
            client.starttls(context=context)
            client.ehlo()
        if username:
            client.login(username, password)
        client.send_message(message)


def _password_recovery_target():
    recovery_email = current_app.config.get("ADMIN_RECOVERY_EMAIL", "").strip()
    if not recovery_email:
        raise RuntimeError("Set ADMIN_RECOVERY_EMAIL to enable password recovery.")
    admin_user = db.session.scalar(select(AdminUser).order_by(AdminUser.id).limit(1))
    if admin_user is None:
        raise RuntimeError("No admin account is available for password recovery.")
    return admin_user, recovery_email


@admin_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("admin.overview"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = db.session.scalar(select(AdminUser).where(AdminUser.username == username))
        if user and user.check_password(password):
            login_user(user, remember=False)
            return redirect(url_for("admin.overview"))
        flash("The username or password was not recognised.", "error")
    return render_template("admin_login.html")


@admin_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if current_user.is_authenticated:
        return redirect(url_for("admin.overview"))
    if request.method == "GET":
        return render_template("admin_forgot_password.html")

    try:
        admin_user, recovery_email = _password_recovery_target()
    except RuntimeError as error:
        current_app.logger.error("Admin password recovery is unavailable: %s", error)
        flash("Password recovery is not configured. Contact the site owner.", "error")
        return render_template("admin_forgot_password.html"), 503

    now = datetime.now(timezone.utc)
    reset = db.session.scalar(
        select(AdminPasswordReset).where(
            AdminPasswordReset.admin_user_id == admin_user.id
        )
    )
    if reset and now - _utc_datetime(reset.last_sent_at) < PASSWORD_RESET_RESEND_COOLDOWN:
        flash(
            "A code was recently requested. Check the recovery inbox or wait before "
            "trying again.",
            "success",
        )
        return redirect(url_for("admin.reset_password"))

    code = f"{secrets.randbelow(1_000_000):06d}"
    try:
        _send_admin_recovery_email(recovery_email, code)
    except (OSError, RuntimeError, ValueError, smtplib.SMTPException):
        db.session.rollback()
        current_app.logger.exception("Could not send the admin password recovery email")
        flash(
            "The recovery email could not be sent. Try again later or contact the "
            "site owner.",
            "error",
        )
        return render_template("admin_forgot_password.html"), 503

    if reset is None:
        reset = AdminPasswordReset(admin_user_id=admin_user.id)
    reset.set_code(code)
    reset.expires_at = now + PASSWORD_RESET_CODE_TTL
    reset.attempts = 0
    reset.last_sent_at = now
    db.session.add(reset)
    db.session.commit()
    flash("A one-time code was sent to the configured recovery email.", "success")
    return redirect(url_for("admin.reset_password"))


@admin_bp.route("/reset-password", methods=["GET", "POST"])
def reset_password():
    if current_user.is_authenticated:
        return redirect(url_for("admin.overview"))
    if request.method == "GET":
        return render_template("admin_reset_password.html")

    code = request.form.get("code", "").strip()
    new_password = request.form.get("new_password", "")
    confirm_password = request.form.get("confirm_password", "")
    if len(new_password) < 12 or len(new_password) > 128:
        flash("The new password must be between 12 and 128 characters.", "error")
        return render_template("admin_reset_password.html")
    if new_password != confirm_password:
        flash("The new passwords do not match.", "error")
        return render_template("admin_reset_password.html")

    admin_user = db.session.scalar(select(AdminUser).order_by(AdminUser.id).limit(1))
    reset = None
    if admin_user:
        reset = db.session.scalar(
            select(AdminPasswordReset).where(
                AdminPasswordReset.admin_user_id == admin_user.id
            )
        )
    now = datetime.now(timezone.utc)
    if reset and _utc_datetime(reset.expires_at) <= now:
        db.session.delete(reset)
        db.session.commit()
        reset = None

    if (
        admin_user is None
        or reset is None
        or reset.attempts >= PASSWORD_RESET_MAX_ATTEMPTS
        or not re.fullmatch(r"\d{6}", code)
        or not reset.check_code(code)
    ):
        if reset and reset.attempts < PASSWORD_RESET_MAX_ATTEMPTS:
            reset.attempts += 1
            db.session.commit()
        flash(
            "The code is invalid or expired. Request a new code and try again.",
            "error",
        )
        return render_template("admin_reset_password.html")

    admin_user.set_password(new_password)
    db.session.delete(reset)
    db.session.commit()
    flash(
        "Your admin password has been reset. Sign in with the new password.",
        "success",
    )
    return redirect(url_for("admin.login"))


@admin_bp.post("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("admin.login"))


@admin_bp.get("/")
@login_required
def overview():
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    start, end = month_bounds(today.year, today.month)
    today_income = income_for_period(today, today + timedelta(days=1))
    month_income = income_for_period(start, end)
    month_expenses = expenses_for_period(start, end)
    pending_count = db.session.scalar(
        select(func.count(Booking.id)).where(Booking.status == "pending")
    ) or 0
    completed_count = db.session.scalar(
        select(func.count(Booking.id)).where(Booking.status == "completed")
    ) or 0
    recent_bookings = db.session.scalars(
        select(Booking).order_by(Booking.created_at.desc()).limit(6)
    ).all()
    return render_template(
        "admin.html",
        section="overview",
        today_income=today_income,
        month_income=month_income,
        month_expenses=month_expenses,
        net_profit=month_income - month_expenses,
        pending_count=pending_count,
        completed_count=completed_count,
        bookings=recent_bookings,
        services=[],
        report_data=None,
    )


@admin_bp.get("/bookings")
@login_required
def bookings_page():
    return render_template("admin.html", section="bookings", bookings=[], services=[], report_data=None)


@admin_bp.get("/services")
@login_required
def services_page():
    services = db.session.scalars(select(Service).order_by(Service.id)).all()
    return render_template("admin.html", section="services", bookings=[], services=services, report_data=None)


@admin_bp.get("/income")
@login_required
def income_page():
    entries = db.session.scalars(
        select(Income).join(Booking).order_by(Income.received_at.desc()).limit(100)
    ).all()
    return render_template("admin.html", section="income", bookings=entries, services=[], report_data=None)


@admin_bp.get("/expenses")
@login_required
def expenses_page():
    entries = db.session.scalars(
        select(Expense).order_by(Expense.expense_date.desc()).limit(100)
    ).all()
    return render_template("admin.html", section="expenses", bookings=entries, services=[], report_data=None)


@admin_bp.get("/reports")
@login_required
def reports_page():
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    years = report_years(today)
    try:
        year, month = int(request.args.get("year", today.year)), int(
            request.args.get("month", today.month)
        )
        if month not in range(1, 13) or year not in years:
            raise ValueError
    except ValueError:
        year, month = today.year, today.month

    start, end = month_bounds(year, month)
    income = income_for_booking_period(start, end)
    expenses = expenses_for_period(start, end)
    service_rows = db.session.execute(
        select(Service.name, func.coalesce(func.sum(Booking.amount), 0))
        .join(Booking, Booking.service_id == Service.id)
        .where(
            Booking.booking_date >= start,
            Booking.booking_date < end,
            Booking.status != "cancelled",
        )
        .group_by(Service.id, Service.name)
        .order_by(Service.name)
    ).all()
    daily_rows = db.session.execute(
        select(Booking.booking_date, func.sum(Booking.amount))
        .where(
            Booking.booking_date >= start,
            Booking.booking_date < end,
            Booking.status != "cancelled",
        )
        .group_by(Booking.booking_date)
        .order_by(Booking.booking_date)
    ).all()
    category_rows = db.session.execute(
        select(Expense.category, func.coalesce(func.sum(Expense.amount), 0))
        .where(
            Expense.expense_date >= start,
            Expense.expense_date < end,
        )
        .group_by(Expense.category)
        .order_by(Expense.category)
    ).all()
    previous_start, previous_end = month_bounds(
        year - (month == 1), 12 if month == 1 else month - 1
    )
    previous_income = income_for_booking_period(previous_start, previous_end)
    report_data = {
        "service_labels": [row[0] for row in service_rows],
        "service_values": [float(row[1]) for row in service_rows],
        "daily_labels": [day.isoformat() for day, _amount in daily_rows],
        "daily_values": [float(amount) for _day, amount in daily_rows],
        "category_labels": [row[0] for row in category_rows],
        "category_values": [float(row[1]) for row in category_rows],
        "comparison": [float(previous_income), float(income)],
    }
    return render_template(
        "admin.html",
        section="reports",
        bookings=[],
        services=[],
        report_data=report_data,
        report_income=income,
        report_expenses=expenses,
        report_profit=income - expenses,
        report_year=year,
        report_years=years,
        report_month=month,
    )


@admin_bp.get("/settings")
@login_required
def settings_page():
    from muthu.translations import HOME_TRANSLATIONS

    english_copy = HOME_TRANSLATIONS["en"]
    settings = {
        "business_name": "MUTHU",
        "business_tagline": "3D WHEEL ALIGNMENT",
        "page_title": "Muthu 3D Wheel Alignment | Vadamadhurai",
        "meta_description": english_copy["meta_description"],
        "hero_headline_first": english_copy["hero_headline_first"],
        "hero_headline_second": english_copy["hero_headline_second"],
        "hero_description": english_copy["hero_description"],
        "hero_image_url": (
            "https://images.unsplash.com/photo-1486262715619-67b85e0b08d3"
            "?auto=format&fit=crop&w=1800&q=88"
        ),
        "logo_url": "",
        "about_description": "",
        "workshop_image_1": (
            "https://images.unsplash.com/photo-1486262715619-67b85e0b08d3"
            "?auto=format&fit=crop&w=1500&q=85"
        ),
        "workshop_image_2": (
            "https://images.unsplash.com/photo-1558981806-ec527fa84c39"
            "?auto=format&fit=crop&w=900&q=85"
        ),
        "workshop_image_3": (
            "https://images.unsplash.com/photo-1503376780353-7e6692767b70"
            "?auto=format&fit=crop&w=900&q=85"
        ),
        "business_hours": "",
        "social_facebook_url": "",
        "social_instagram_url": "",
        "social_youtube_url": "",
        "social_whatsapp_url": "",
    }
    settings.update({
        item.key: item.value
        for item in db.session.scalars(select(SiteSetting)).all()
    })
    gallery_images = db.session.scalars(
        select(GalleryImage).order_by(GalleryImage.position)
    ).all()
    if gallery_images:
        settings["workshop_gallery"] = [image.image_url for image in gallery_images]
    elif settings.get("workshop_gallery_configured") == "1":
        settings["workshop_gallery"] = []
    else:
        settings["workshop_gallery"] = [
            settings["workshop_image_1"],
            settings["workshop_image_2"],
            settings["workshop_image_3"],
        ]
        settings["workshop_gallery"] = [
            image_url for image_url in settings["workshop_gallery"] if image_url
        ]
    return render_template("admin.html", section="settings", bookings=[], services=[], settings=settings, report_data=None)


@admin_bp.get("/api/bookings")
@login_required
def api_bookings():
    query = select(Booking).join(Service)
    search = request.args.get("search", "").strip()
    status = request.args.get("status", "").strip()
    if search:
        pattern = f"%{search}%"
        query = query.where(
            or_(
                Booking.booking_id.ilike(pattern),
                Booking.phone.ilike(pattern),
                Service.name.ilike(pattern),
            )
        )
    if status in VALID_STATUSES:
        query = query.where(Booking.status == status)
    sort = request.args.get("sort", "newest")
    if sort == "oldest":
        query = query.order_by(Booking.booking_date, Booking.booking_time)
    elif sort == "date":
        query = query.order_by(Booking.booking_date.desc(), Booking.booking_time)
    else:
        query = query.order_by(Booking.created_at.desc())
    items = db.session.scalars(query.limit(250)).all()
    return jsonify(
        [
            {
                "id": item.booking_id,
                "phone": item.phone,
                "service": item.service.name,
                "date": item.booking_date.isoformat(),
                "time": item.booking_time.strftime("%H:%M"),
                "amount": float(item.amount),
                "status": item.status,
            }
            for item in items
        ]
    )


@admin_bp.patch("/api/bookings/<booking_id>")
@login_required
def update_booking(booking_id):
    booking = db.session.scalar(
        select(Booking).where(Booking.booking_id == booking_id).with_for_update()
    )
    data = request.get_json(silent=True) or {}
    if booking is None:
        return jsonify({"error": "Booking not found."}), 404
    status = data.get("status", booking.status)
    if status not in VALID_STATUSES:
        return jsonify({"error": "Choose a valid booking status."}), 422
    if booking.status == "completed" and status != "completed":
        return jsonify({"error": "A completed booking cannot be reopened or cancelled."}), 422
    if "amount" in data:
        try:
            amount = Decimal(str(data["amount"]))
            if not amount.is_finite() or amount < 0 or amount > Decimal("99999999"):
                raise ValueError
        except (InvalidOperation, ValueError):
            return jsonify({"error": "Enter a valid non-negative booking amount."}), 422
        if booking.income is not None and amount != booking.amount:
            return jsonify({"error": "A recorded income amount cannot be changed here."}), 422
        booking.amount = amount.quantize(Decimal("0.01"))
    if status == "completed" and booking.amount <= 0:
        return jsonify({"error": "Set a positive final amount before completing this booking."}), 422
    booking.status = status
    if status == "completed" and booking.income is None:
        db.session.add(
            Income(
                booking=booking,
                amount=booking.amount,
                description=f"{booking.service.name} · {booking.booking_id}",
            )
        )
    db.session.commit()
    return jsonify({"ok": True, "status": booking.status})


@admin_bp.post("/api/expenses")
@login_required
def create_expense():
    data = request.get_json(silent=True) or {}
    description = str(data.get("description", "")).strip()
    category = str(data.get("category", "")).strip()
    date_text = str(data.get("date", "")).strip()
    try:
        amount = Decimal(str(data.get("amount", "")))
        expense_date = date.fromisoformat(date_text)
        if not amount.is_finite() or amount <= 0 or amount > Decimal("99999999"):
            raise ValueError
    except (InvalidOperation, ValueError):
        return jsonify({"errors": {"amount": "Enter a valid amount and expense date."}}), 422
    if not description or len(description) > 200 or not category or len(category) > 80:
        return jsonify({"errors": {"description": "Enter a description and category."}}), 422
    db.session.add(
        Expense(
            description=description,
            category=category,
            amount=amount.quantize(Decimal("0.01")),
            expense_date=expense_date,
        )
    )
    db.session.commit()
    return jsonify({"ok": True}), 201


@admin_bp.post("/api/services/<int:service_id>")
@login_required
def update_service(service_id):
    service = db.session.get(Service, service_id)
    data = request.get_json(silent=True) or {}
    if service is None:
        return jsonify({"error": "Service not found."}), 404
    try:
        price = Decimal(str(data.get("price", "")))
        if not price.is_finite() or price < 0 or price > Decimal("99999999"):
            raise ValueError
    except (InvalidOperation, ValueError):
        return jsonify({"error": "Enter a valid non-negative service price."}), 422
    service.base_price = price.quantize(Decimal("0.01"))
    service.active = bool(data.get("active"))
    if "image_url" in data:
        image_url = data["image_url"]
        if (
            not isinstance(image_url, str)
            or len(image_url.strip()) > 1000
            or not _is_site_image_url(image_url.strip())
        ):
            return jsonify({"error": "Use a valid HTTPS image URL or upload an image."}), 422
        service.image_url = image_url.strip()
    db.session.commit()
    return jsonify({"ok": True})


@admin_bp.post("/api/services")
@login_required
def create_service():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Enter valid service details."}), 422
    name = data.get("name")
    description = data.get("description")
    if not isinstance(name, str) or not isinstance(description, str):
        return jsonify({"error": "Enter a service name and description."}), 422
    name = name.strip()
    description = description.strip()
    if not name or len(name) > 120 or not description or len(description) > 500:
        return jsonify({"error": "Enter a service name (up to 120 characters) and description (up to 500 characters)."}), 422
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not slug:
        slug = f"service-{uuid.uuid4().hex[:8]}"
    if len(slug) > 100:
        slug = slug[:100].rstrip("-")
    if db.session.scalar(select(Service.id).where(Service.slug == slug)):
        return jsonify({"error": "A service with this name already exists. Choose a different name."}), 422
    try:
        price = Decimal(str(data.get("price", "0") or "0"))
        if not price.is_finite() or price < 0 or price > Decimal("99999999"):
            raise ValueError
    except (InvalidOperation, ValueError):
        return jsonify({"error": "Enter a valid non-negative service price."}), 422
    active = data.get("active", True)
    if not isinstance(active, bool):
        return jsonify({"error": "Choose whether this service should be visible on the website."}), 422
    image_url = data.get("image_url", "")
    if not isinstance(image_url, str):
        return jsonify({"error": "Enter a valid image URL or upload an image."}), 422
    image_url = image_url.strip() or (
        "https://images.unsplash.com/photo-1486262715619-67b85e0b08d3"
        "?auto=format&fit=crop&w=1400&q=85"
    )
    if len(image_url) > 500 or not _is_site_image_url(image_url):
        return jsonify({"error": "Use a valid HTTPS image URL or upload an image (up to 500 characters)."}), 422
    service = Service(
        slug=slug,
        name=name,
        description=description,
        image_url=image_url,
        base_price=price.quantize(Decimal("0.01")),
        active=active,
    )
    db.session.add(service)
    db.session.commit()
    return jsonify({"ok": True, "service_id": service.id, "slug": service.slug}), 201


@admin_bp.post("/api/services/<int:service_id>/image")
@login_required
def update_service_image(service_id):
    service = db.session.get(Service, service_id)
    if service is None:
        return jsonify({"error": "Service not found."}), 404
    data = request.get_json(silent=True) or {}
    image_url = data.get("image_url")
    if (
        not isinstance(image_url, str)
        or len(image_url.strip()) > 1000
        or not _is_site_image_url(image_url.strip())
    ):
        return jsonify({"error": "Enter a valid HTTPS image URL or upload an image."}), 422
    service.image_url = image_url.strip()
    db.session.commit()
    return jsonify({"ok": True, "image_url": service.image_url})


@admin_bp.post("/api/settings")
@login_required
def update_settings():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Enter valid website settings."}), 422
    allowed = {
        "business_phone": (30, True),
        "business_location": (200, True),
        "business_map_embed_url": (2000, True),
        "business_map_directions_url": (1000, True),
        "business_name": (100, True),
        "business_tagline": (120, True),
        "page_title": (200, True),
        "meta_description": (500, True),
        "hero_headline_first": (200, True),
        "hero_headline_second": (200, True),
        "hero_description": (800, True),
        "hero_image_url": (1000, True),
        "logo_url": (1000, False),
        "about_description": (1500, False),
        "workshop_image_1": (1000, False),
        "workshop_image_2": (1000, False),
        "workshop_image_3": (1000, False),
        "business_hours": (1000, False),
        "social_facebook_url": (500, False),
        "social_instagram_url": (500, False),
        "social_youtube_url": (500, False),
        "social_whatsapp_url": (500, False),
    }
    for key, (limit, required) in allowed.items():
        if key not in data:
            continue
        if not isinstance(data[key], str):
            return jsonify({"error": f"Enter a valid value for {key.replace('_', ' ')}."}), 422
        value = data[key].strip()
        if (required and not value) or len(value) > limit:
            return jsonify({"error": f"Enter a valid value for {key.replace('_', ' ')}."}), 422
        if key == "business_map_embed_url":
            try:
                parsed = urlsplit(value)
                valid_map_url = (
                    parsed.scheme == "https"
                    and parsed.hostname == "www.google.com"
                    and parsed.path == "/maps/embed"
                    and bool(parsed.query)
                )
            except ValueError:
                valid_map_url = False
            if not valid_map_url:
                return jsonify({"error": "Use the Google Maps embed URL from the map's Share menu."}), 422
        if key == "business_map_directions_url":
            try:
                parsed = urlsplit(value)
                valid_directions_url = (
                    parsed.scheme == "https"
                    and parsed.hostname == "www.google.com"
                    and parsed.path in {"/maps/dir/", "/maps/search/"}
                    and bool(parsed.query)
                )
            except ValueError:
                valid_directions_url = False
            if not valid_directions_url:
                return jsonify({"error": "Use a Google Maps directions or search link."}), 422
        if key == "logo_url" and value:
            if not _is_site_image_url(value):
                return jsonify({"error": "Use an HTTPS logo URL or upload an image."}), 422
        if key in {
            "hero_image_url",
            "workshop_image_1",
            "workshop_image_2",
            "workshop_image_3",
        } and value and not _is_site_image_url(value):
            return jsonify({"error": "Use a valid HTTPS image URL or upload an image."}), 422
        if key in {
            "social_facebook_url",
            "social_instagram_url",
            "social_youtube_url",
            "social_whatsapp_url",
        } and value and not _is_https_url(value):
            return jsonify({"error": f"Use an HTTPS URL for {key.replace('_', ' ')}."}), 422
        setting = db.session.get(SiteSetting, key)
        if setting is None:
            db.session.add(SiteSetting(key=key, value=value))
        else:
            setting.value = value
    if "workshop_gallery" in data:
        gallery = data["workshop_gallery"]
        if (
            not isinstance(gallery, list)
            or len(gallery) > 12
            or any(
                not isinstance(image_url, str)
                or len(image_url.strip()) > 1000
                or not _is_site_image_url(image_url.strip())
                for image_url in gallery
            )
        ):
            return jsonify({"error": "Add up to 12 valid HTTPS gallery image URLs."}), 422
        db.session.query(GalleryImage).delete()
        db.session.add_all(
            GalleryImage(image_url=image_url.strip(), position=position)
            for position, image_url in enumerate(gallery)
        )
        gallery_flag = db.session.get(SiteSetting, "workshop_gallery_configured")
        if gallery_flag is None:
            db.session.add(SiteSetting(key="workshop_gallery_configured", value="1"))
        else:
            gallery_flag.value = "1"
    db.session.commit()
    return jsonify({"ok": True})


def _is_https_url(value):
    try:
        parsed = urlsplit(value)
        return parsed.scheme == "https" and bool(parsed.hostname)
    except ValueError:
        return False


def _is_site_image_url(value):
    local_image = bool(
        re.fullmatch(r"/site-assets/[A-Za-z0-9_-]+\.(?:png|jpe?g|webp)", value)
    )
    return local_image or _is_https_url(value)


@admin_bp.post("/api/site-logo")
@login_required
def upload_site_logo():
    result, status = _save_site_image("logo")
    if status != 200:
        return jsonify(result), status
    logo_url = result["image_url"]
    setting = db.session.get(SiteSetting, "logo_url")
    if setting is None:
        db.session.add(SiteSetting(key="logo_url", value=logo_url))
    else:
        setting.value = logo_url
    db.session.commit()
    return jsonify({"ok": True, "logo_url": logo_url})


@admin_bp.post("/api/site-image")
@login_required
def upload_site_image():
    result, status = _save_site_image("image")
    return jsonify(result), status


@admin_bp.post("/api/hero-image")
@login_required
def upload_hero_image():
    result, status = _save_site_image("image")
    if status != 200:
        return jsonify(result), status
    image_url = result["image_url"]
    setting = db.session.get(SiteSetting, "hero_image_url")
    if setting is None:
        db.session.add(SiteSetting(key="hero_image_url", value=image_url))
    else:
        setting.value = image_url
    db.session.commit()
    return jsonify({"ok": True, "image_url": image_url})


def _save_site_image(field_name):
    if request.content_length and request.content_length > MAX_SITE_IMAGE_SIZE + 65536:
        return {"error": "The image file must be 5 MB or smaller."}, 413
    image = request.files.get(field_name)
    if image is None or not image.filename:
        return {"error": "Choose an image to upload."}, 422

    extension = os.path.splitext(image.filename)[1].lower()
    if extension not in {".png", ".jpg", ".jpeg", ".webp"}:
        return {"error": "Upload a PNG, JPG, or WebP image."}, 422
    content = image.read(MAX_SITE_IMAGE_SIZE + 1)
    if len(content) > MAX_SITE_IMAGE_SIZE:
        return {"error": "The image file must be 5 MB or smaller."}, 413
    valid_signature = (
        (extension == ".png" and content.startswith(b"\x89PNG\r\n\x1a\n"))
        or (extension in {".jpg", ".jpeg"} and content.startswith(b"\xff\xd8\xff"))
        or (
            extension == ".webp"
            and len(content) >= 12
            and content[:4] == b"RIFF"
            and content[8:12] == b"WEBP"
        )
    )
    if not valid_signature:
        return {"error": "The uploaded file does not match its image type."}, 422

    filename = f"{uuid.uuid4().hex}{extension}"
    asset_directory = os.path.join(current_app.instance_path, "site-assets")
    os.makedirs(asset_directory, exist_ok=True)
    with open(os.path.join(asset_directory, filename), "wb") as asset_file:
        asset_file.write(content)

    return {"ok": True, "image_url": url_for("public.site_asset", filename=filename)}, 200


@admin_bp.post("/api/account")
@login_required
def update_admin_account():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Enter valid admin account details."}), 422
    username = data.get("username")
    current_password = data.get("current_password")
    new_password = data.get("new_password", "")
    confirm_password = data.get("confirm_password", "")
    if not all(
        isinstance(value, str)
        for value in (username, current_password, new_password, confirm_password)
    ):
        return jsonify({"error": "Enter valid admin account details."}), 422
    username = username.strip()

    if not username or len(username) > 80:
        return jsonify({"error": "Enter a username between 1 and 80 characters."}), 422
    if not current_user.check_password(current_password):
        return jsonify({"error": "Your current password is incorrect."}), 422
    if db.session.scalar(
        select(AdminUser.id).where(
            AdminUser.username == username, AdminUser.id != current_user.id
        )
    ):
        return jsonify({"error": "That username is already in use."}), 422
    if bool(new_password) != bool(confirm_password):
        return jsonify({"error": "Enter and confirm the new password."}), 422
    if new_password and len(new_password) < 12:
        return jsonify({"error": "The new password must be at least 12 characters."}), 422
    if len(new_password) > 128:
        return jsonify({"error": "The new password cannot exceed 128 characters."}), 422
    if new_password and new_password != confirm_password:
        return jsonify({"error": "The new passwords do not match."}), 422
    if username == current_user.username and not new_password:
        return jsonify({"error": "Change your username or enter a new password."}), 422

    current_user.username = username
    if new_password:
        current_user.set_password(new_password)
    db.session.commit()
    return jsonify({"ok": True})


@admin_bp.get("/reports/export.csv")
@login_required
def export_report_csv():
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    years = report_years(today)
    try:
        year, month = int(request.args.get("year", today.year)), int(
            request.args.get("month", today.month)
        )
        if month not in range(1, 13) or year not in years:
            raise ValueError
    except ValueError:
        return jsonify({"error": "Choose a valid report month."}), 422

    start, end = month_bounds(year, month)
    income_rows = db.session.execute(
        select(Booking.booking_date, Booking.booking_id, Service.name, Income.amount)
        .join(Booking, Income.booking_id == Booking.id)
        .join(Service, Booking.service_id == Service.id)
        .where(
            Booking.booking_date >= start,
            Booking.booking_date < end,
        )
        .order_by(Booking.booking_date, Income.received_at)
    ).all()
    expense_rows = db.session.scalars(
        select(Expense)
        .where(Expense.expense_date >= start, Expense.expense_date < end)
        .order_by(Expense.expense_date)
    ).all()
    total_income = income_for_booking_period(start, end)
    total_expenses = expenses_for_period(start, end)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Muthu 3D Wheel Alignment Monthly Report"])
    writer.writerow(["Month", f"{date(year, month, 1):%B %Y}"])
    writer.writerow(["Type", "Date", "Reference / Description", "Category / Service", "Amount"])
    for booking_date, reference, service_name, amount in income_rows:
        writer.writerow(["Income", booking_date.isoformat(), reference, service_name, amount])
    for expense in expense_rows:
        writer.writerow([
            "Expense",
            expense.expense_date.isoformat(),
            expense.description,
            expense.category,
            expense.amount,
        ])
    writer.writerow([])
    writer.writerow(["Summary", "", "", "Monthly income", total_income])
    writer.writerow(["Summary", "", "", "Monthly expenses", total_expenses])
    writer.writerow(["Summary", "", "", "Net profit", total_income - total_expenses])
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=muthu-income-{year}-{month:02d}.csv"},
    )


@admin_bp.get("/reports/export.pdf")
@login_required
def export_report_pdf():
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    years = report_years(today)
    try:
        year, month = int(request.args.get("year", today.year)), int(
            request.args.get("month", today.month)
        )
        if month not in range(1, 13) or year not in years:
            raise ValueError
    except ValueError:
        return jsonify({"error": "Choose a valid report month."}), 422

    start, end = month_bounds(year, month)
    total_income = income_for_booking_period(start, end)
    total_expenses = expenses_for_period(start, end)
    income_rows = db.session.execute(
        select(Booking.booking_date, Booking.booking_id, Service.name, Income.amount)
        .join(Booking, Income.booking_id == Booking.id)
        .join(Service, Booking.service_id == Service.id)
        .where(
            Booking.booking_date >= start,
            Booking.booking_date < end,
        )
        .order_by(Booking.booking_date, Income.received_at)
    ).all()
    expense_rows = db.session.scalars(
        select(Expense)
        .where(Expense.expense_date >= start, Expense.expense_date < end)
        .order_by(Expense.expense_date)
    ).all()

    output = io.BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=f"Muthu Monthly Report {year}-{month:02d}",
    )
    styles = getSampleStyleSheet()
    story = [
        Paragraph("Muthu 3D Wheel Alignment", styles["Title"]),
        Paragraph(f"Monthly Report - {date(year, month, 1):%B %Y}", styles["Heading2"]),
        Spacer(1, 5 * mm),
    ]
    summary = Table([
        ["Monthly income", f"Rs. {total_income:,.2f}"],
        ["Monthly expenses", f"Rs. {total_expenses:,.2f}"],
        ["Net profit", f"Rs. {(total_income - total_expenses):,.2f}"],
    ], colWidths=[55 * mm, 55 * mm])
    summary.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#edf3f4")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#9aabad")),
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.extend([summary, Spacer(1, 7 * mm), Paragraph("Income", styles["Heading3"])])

    income_table = [["Date", "Booking", "Service", "Amount"]]
    for booking_date, reference, service_name, amount in income_rows:
        income_table.append([
            booking_date.strftime("%d %b %Y"),
            reference,
            service_name,
            f"Rs. {amount:,.2f}",
        ])
    if len(income_table) == 1:
        income_table.append(["-", "No income recorded", "-", "Rs. 0.00"])
    story.append(_make_report_table(income_table, [29 * mm, 38 * mm, 55 * mm, 35 * mm]))

    story.extend([Spacer(1, 7 * mm), Paragraph("Expenses", styles["Heading3"])])
    expense_table = [["Date", "Description", "Category", "Amount"]]
    for expense in expense_rows:
        expense_table.append([
            expense.expense_date.strftime("%d %b %Y"),
            expense.description,
            expense.category,
            f"Rs. {expense.amount:,.2f}",
        ])
    if len(expense_table) == 1:
        expense_table.append(["-", "No expenses recorded", "-", "Rs. 0.00"])
    story.append(_make_report_table(expense_table, [29 * mm, 68 * mm, 40 * mm, 28 * mm]))
    document.build(story)

    return Response(
        output.getvalue(),
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="muthu-report-{year}-{month:02d}.pdf"'},
    )
