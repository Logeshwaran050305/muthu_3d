import base64
import io
import os
import re
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from muthu import _normalize_database_url, create_app, db
from muthu.models import AdminPasswordReset, AdminUser, Booking, Expense, Income, Service


class DatabaseUrlTests(unittest.TestCase):
    def test_normalizes_render_postgres_urls_for_psycopg(self):
        cases = (
            ("postgres://db.example/app", "postgresql+psycopg://db.example/app"),
            ("postgresql://db.example/app", "postgresql+psycopg://db.example/app"),
            (
                "postgresql+psycopg://db.example/app",
                "postgresql+psycopg://db.example/app",
            ),
        )
        for database_url, expected in cases:
            with self.subTest(database_url=database_url):
                self.assertEqual(_normalize_database_url(database_url), expected)


class WorkshopAppTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-key-not-for-production",
                "SQLALCHEMY_DATABASE_URI": "sqlite://",
                "SESSION_COOKIE_SECURE": False,
            }
        )
        self.client = self.app.test_client()
        with self.app.app_context():
            user = AdminUser(username="workshop")
            user.set_password("test-password")
            db.session.add(user)
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def book(self):
        with self.app.app_context():
            service = db.session.query(Service).filter_by(slug="car-washing").one()
            service_slug = service.slug
        return self.client.post(
            "/api/bookings",
            json={
                "phone": "7200693638",
                "service": service_slug,
                "date": (date.today() + timedelta(days=1)).isoformat(),
                "time": "10:00",
                "vehicle_model": "Test vehicle",
                "notes": "",
            },
        )

    def login_admin(self):
        response = self.client.get("/admin/login")
        token = re.search(
            rb'name="csrf_token" value="([^"]+)"', response.data
        ).group(1).decode()
        response = self.client.post(
            "/admin/login",
            data={
                "username": "workshop",
                "password": "test-password",
                "csrf_token": token,
            },
        )
        self.assertEqual(response.status_code, 302)
        return token

    def csrf_token_for(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        return re.search(
            rb'name="csrf_token" value="([^"]+)"', response.data
        ).group(1).decode()

    def test_admin_can_reset_password_with_a_single_use_email_code(self):
        self.app.config["ADMIN_RECOVERY_EMAIL"] = "owner@example.test"
        sent_codes = []

        with patch(
            "muthu.admin._send_admin_recovery_email",
            side_effect=lambda recipient, code: sent_codes.append((recipient, code)),
        ) as send_email:
            csrf = self.csrf_token_for("/admin/forgot-password")
            response = self.client.post(
                "/admin/forgot-password", data={"csrf_token": csrf}
            )
            self.assertEqual(response.status_code, 302)
            self.assertTrue(response.headers["Location"].endswith("/admin/reset-password"))

            response = self.client.post(
                "/admin/forgot-password", data={"csrf_token": csrf}
            )
            self.assertEqual(response.status_code, 302)
            send_email.assert_called_once()

        recipient, code = sent_codes[0]
        self.assertEqual(recipient, "owner@example.test")
        self.assertRegex(code, r"^\d{6}$")
        with self.app.app_context():
            reset = db.session.query(AdminPasswordReset).one()
            self.assertNotEqual(reset.code_hash, code)
            self.assertTrue(reset.check_code(code))

        csrf = self.csrf_token_for("/admin/reset-password")
        response = self.client.post(
            "/admin/reset-password",
            data={
                "csrf_token": csrf,
                "code": code,
                "new_password": "a-recovered-secure-password",
                "confirm_password": "a-recovered-secure-password",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/admin/login"))
        with self.app.app_context():
            user = db.session.query(AdminUser).one()
            self.assertTrue(user.check_password("a-recovered-secure-password"))
            self.assertEqual(db.session.query(AdminPasswordReset).count(), 0)

    def test_admin_password_recovery_rejects_expired_codes(self):
        self.app.config["ADMIN_RECOVERY_EMAIL"] = "owner@example.test"
        sent_codes = []
        with patch(
            "muthu.admin._send_admin_recovery_email",
            side_effect=lambda recipient, code: sent_codes.append(code),
        ):
            csrf = self.csrf_token_for("/admin/forgot-password")
            response = self.client.post(
                "/admin/forgot-password", data={"csrf_token": csrf}
            )
            self.assertEqual(response.status_code, 302)

        with self.app.app_context():
            reset = db.session.query(AdminPasswordReset).one()
            reset.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
            db.session.commit()

        csrf = self.csrf_token_for("/admin/reset-password")
        response = self.client.post(
            "/admin/reset-password",
            data={
                "csrf_token": csrf,
                "code": sent_codes[0],
                "new_password": "a-recovered-secure-password",
                "confirm_password": "a-recovered-secure-password",
            },
        )
        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            user = db.session.query(AdminUser).one()
            self.assertTrue(user.check_password("test-password"))
            self.assertEqual(db.session.query(AdminPasswordReset).count(), 0)

    def test_admin_password_recovery_locks_code_after_five_wrong_attempts(self):
        self.app.config["ADMIN_RECOVERY_EMAIL"] = "owner@example.test"
        sent_codes = []
        with patch(
            "muthu.admin._send_admin_recovery_email",
            side_effect=lambda recipient, code: sent_codes.append(code),
        ):
            csrf = self.csrf_token_for("/admin/forgot-password")
            response = self.client.post(
                "/admin/forgot-password", data={"csrf_token": csrf}
            )
            self.assertEqual(response.status_code, 302)

        valid_code = sent_codes[0]
        wrong_code = "000000" if valid_code != "000000" else "000001"
        csrf = self.csrf_token_for("/admin/reset-password")
        form_data = {
            "csrf_token": csrf,
            "code": wrong_code,
            "new_password": "a-recovered-secure-password",
            "confirm_password": "a-recovered-secure-password",
        }
        for _ in range(5):
            response = self.client.post("/admin/reset-password", data=form_data)
            self.assertEqual(response.status_code, 200)

        form_data["code"] = valid_code
        response = self.client.post("/admin/reset-password", data=form_data)
        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            user = db.session.query(AdminUser).one()
            self.assertTrue(user.check_password("test-password"))

    def test_admin_password_recovery_requires_email_configuration(self):
        self.app.config["ADMIN_RECOVERY_EMAIL"] = ""
        response = self.client.get("/admin/login")
        self.assertIn(b"Forgot your password?", response.data)
        csrf = self.csrf_token_for("/admin/forgot-password")
        response = self.client.post(
            "/admin/forgot-password", data={"csrf_token": csrf}
        )
        self.assertEqual(response.status_code, 503)
        self.assertIn(b"Password recovery is not configured", response.data)

    def test_admin_password_recovery_reports_missing_smtp_configuration(self):
        self.app.config["ADMIN_RECOVERY_EMAIL"] = "owner@example.test"
        self.app.config["SMTP_HOST"] = ""
        self.app.config["SMTP_FROM_EMAIL"] = ""
        csrf = self.csrf_token_for("/admin/forgot-password")
        response = self.client.post(
            "/admin/forgot-password", data={"csrf_token": csrf}
        )
        self.assertEqual(response.status_code, 503)
        self.assertIn(b"The recovery email could not be sent", response.data)
        with self.app.app_context():
            self.assertEqual(db.session.query(AdminPasswordReset).count(), 0)

    def test_booking_is_validated_and_gets_a_unique_reference(self):
        response = self.book()
        self.assertEqual(response.status_code, 201)
        reference = response.get_json()["booking_id"]
        self.assertRegex(reference, r"^MWA-[A-Z0-9]{8}$")
        second = self.book()
        self.assertEqual(second.status_code, 201)
        self.assertNotEqual(reference, second.get_json()["booking_id"])

        invalid = self.client.post(
            "/api/bookings",
            json={"phone": "", "service": "missing", "date": "not-a-date", "time": ""},
        )
        self.assertEqual(invalid.status_code, 422)
        self.assertIn("phone", invalid.get_json()["errors"])
        invalid_phone = self.client.post(
            "/api/bookings",
            json={
                "phone": "call 123",
                "service": "car-washing",
                "date": (date.today() + timedelta(days=1)).isoformat(),
                "time": "10:00",
            },
        )
        self.assertIn("phone", invalid_phone.get_json()["errors"])

    def test_only_completed_bookings_create_one_income_record(self):
        booking_response = self.book()
        self.assertEqual(booking_response.status_code, 201)
        reference = booking_response.get_json()["booking_id"]
        csrf = self.login_admin()
        endpoint = f"/admin/api/bookings/{reference}"

        incomplete = self.client.patch(
            endpoint,
            json={"status": "completed"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(incomplete.status_code, 422)
        first = self.client.patch(
            endpoint,
            json={"amount": "625.50"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(first.status_code, 200)
        first = self.client.patch(
            endpoint,
            json={"status": "completed"},
            headers={"X-CSRF-Token": csrf},
        )
        second = self.client.patch(
            endpoint,
            json={"status": "completed"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        reopened = self.client.patch(
            endpoint,
            json={"status": "pending"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(reopened.status_code, 422)
        with self.app.app_context():
            self.assertEqual(db.session.query(Income).count(), 1)
            self.assertEqual(float(db.session.query(Income).one().amount), 625.50)
            self.assertEqual(
                db.session.query(Booking).filter_by(booking_id=reference).one().status,
                "completed",
            )

    def test_admin_api_requires_authentication_and_csrf(self):
        self.assertEqual(self.client.get("/admin/api/bookings").status_code, 401)
        csrf = self.login_admin()
        payload = {
            "business_phone": "7200693638",
            "business_location": "Vadamadhurai",
            "business_map_embed_url": "https://www.google.com/maps/embed?pb=test-map",
            "business_map_directions_url": (
                "https://www.google.com/maps/dir/?api=1"
                "&destination=10.4462374%2C78.1021937"
                "&destination_place_id=ChIJRZqx23cHqjsRrBKTJK7w5hs"
            ),
        }
        response = self.client.post("/admin/api/settings", json=payload)
        self.assertEqual(response.status_code, 400)
        response = self.client.post(
            "/admin/api/settings",
            json=payload,
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 200)
        invalid_map = dict(payload, business_map_embed_url="https://example.com/maps/embed?pb=test")
        response = self.client.post(
            "/admin/api/settings",
            json=invalid_map,
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 422)
        invalid_directions = dict(
            payload, business_map_directions_url="https://example.com/directions"
        )
        response = self.client.post(
            "/admin/api/settings",
            json=invalid_directions,
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 422)

    def test_admin_can_change_login_username_and_password(self):
        csrf = self.login_admin()
        response = self.client.post(
            "/admin/api/account",
            json={
                "username": "new-workshop",
                "current_password": "test-password",
                "new_password": "a-new-secure-password",
                "confirm_password": "a-new-secure-password",
            },
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 200)

        with self.app.app_context():
            user = db.session.query(AdminUser).one()
            self.assertEqual(user.username, "new-workshop")
            self.assertTrue(user.check_password("a-new-secure-password"))
            self.assertFalse(user.check_password("test-password"))

        self.client.post("/admin/logout", data={"csrf_token": csrf})
        login_page = self.client.get("/admin/login")
        new_csrf = re.search(
            rb'name="csrf_token" value="([^"]+)"', login_page.data
        ).group(1).decode()
        response = self.client.post(
            "/admin/login",
            data={
                "username": "new-workshop",
                "password": "a-new-secure-password",
                "csrf_token": new_csrf,
            },
        )
        self.assertEqual(response.status_code, 302)

    def test_admin_account_change_requires_current_password(self):
        csrf = self.login_admin()
        response = self.client.post(
            "/admin/api/account",
            json={
                "username": "new-workshop",
                "current_password": "wrong-password",
                "new_password": "",
                "confirm_password": "",
            },
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.get_json()["error"], "Your current password is incorrect."
        )

    def test_admin_can_customize_customer_website_content(self):
        csrf = self.login_admin()
        settings_page = self.client.get("/admin/settings")
        self.assertEqual(settings_page.status_code, 200)
        self.assertIn(b"Homepage hero", settings_page.data)
        self.assertIn(b"Upload logo", settings_page.data)
        response = self.client.post(
            "/admin/api/settings",
            json={
                "business_name": "Muthu Custom",
                "business_tagline": "CARE YOU TRUST",
                "page_title": "Muthu Custom | Dindigul",
                "meta_description": "Custom search description for the workshop.",
                "hero_headline_first": "Custom first line",
                "hero_headline_second": "Custom second line",
                "hero_description": "Custom homepage description.",
                "hero_image_url": "https://example.com/hero.jpg",
                "about_description": "Welcome to our workshop.",
                "workshop_image_1": "https://example.com/workshop.jpg",
                "business_hours": "Monday to Saturday: 9 AM to 6 PM",
                "social_instagram_url": "https://instagram.com/muthu",
            },
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 200)

        english = self.client.get("/")
        html = english.get_data(as_text=True)
        self.assertIn("<title>Muthu Custom | Dindigul</title>", html)
        self.assertIn("<strong>Muthu Custom</strong>", html)
        self.assertIn("Custom first line", html)
        self.assertIn("Welcome to our workshop.", html)
        self.assertIn("Monday to Saturday: 9 AM to 6 PM", html)
        self.assertIn('href="https://instagram.com/muthu"', html)
        self.assertIn('src="https://example.com/workshop.jpg"', html)

        tamil = self.client.get("/?lang=ta")
        self.assertIn(b"Custom first line", tamil.data)
        self.assertIn(b"Muthu Custom", tamil.data)

        invalid_url = self.client.post(
            "/admin/api/settings",
            json={"hero_image_url": "javascript:alert(1)"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(invalid_url.status_code, 422)

    def test_admin_can_add_and_edit_gallery_and_service_images(self):
        csrf = self.login_admin()
        services_admin = self.client.get("/admin/services").get_data(as_text=True)
        self.assertIn("Add a service", services_admin)
        self.assertIn("Booking service images", services_admin)
        self.assertIn("Or upload a photo", services_admin)
        gallery_urls = [
            "https://example.com/gallery-one.jpg",
            "https://example.com/gallery-two.jpg",
            "https://example.com/gallery-three.jpg",
            "https://example.com/gallery-four.jpg",
        ]
        response = self.client.post(
            "/admin/api/settings",
            json={"workshop_gallery": gallery_urls},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 200)
        homepage = self.client.get("/").get_data(as_text=True)
        for image_url in gallery_urls:
            self.assertIn(f'src="{image_url}"', homepage)

        invalid_gallery = self.client.post(
            "/admin/api/settings",
            json={"workshop_gallery": ["javascript:alert(1)"]},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(invalid_gallery.status_code, 422)

        with self.app.app_context():
            service = db.session.query(Service).filter_by(slug="car-washing").one()
            service_id = service.id
        response = self.client.post(
            f"/admin/api/services/{service_id}/image",
            json={"image_url": "https://example.com/updated-service.jpg"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 200)
        homepage = self.client.get("/").get_data(as_text=True)
        self.assertIn('src="https://example.com/updated-service.jpg"', homepage)
        booking_page = self.client.get("/book?service=car-washing").get_data(as_text=True)
        self.assertIn('src="https://example.com/updated-service.jpg"', booking_page)

    def test_admin_can_add_a_service_to_the_website_and_booking_form(self):
        csrf = self.login_admin()
        response = self.client.post(
            "/admin/api/services",
            json={
                "name": "Workshop Tire Balancing",
                "description": "Balance wheels for a smoother ride.",
                "price": "450",
                "image_url": "https://example.com/tire-balancing.jpg",
                "active": True,
            },
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["slug"], "workshop-tire-balancing")

        homepage = self.client.get("/").get_data(as_text=True)
        self.assertIn("Workshop Tire Balancing", homepage)
        self.assertIn('src="https://example.com/tire-balancing.jpg"', homepage)
        booking_page = self.client.get("/book").get_data(as_text=True)
        self.assertIn('value="workshop-tire-balancing"', booking_page)

        duplicate = self.client.post(
            "/admin/api/services",
            json={
                "name": "Workshop Tire Balancing",
                "description": "Duplicate service.",
                "price": "450",
                "active": True,
            },
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(duplicate.status_code, 422)

    def test_admin_can_upload_site_content_images(self):
        csrf = self.login_admin()
        image_bytes = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/cXcAAAAASUVORK5CYII="
        )
        response = self.client.post(
            "/admin/api/site-image",
            data={"image": (io.BytesIO(image_bytes), "hero.png")},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 200)
        image_url = response.get_json()["image_url"]
        filename = image_url.rsplit("/", 1)[-1]
        asset_path = os.path.join(self.app.instance_path, "site-assets", filename)
        try:
            served_image = self.client.get(image_url)
            self.assertEqual(served_image.status_code, 200)
            self.assertEqual(served_image.data, image_bytes)
            served_image.close()
        finally:
            os.remove(asset_path)

    def test_hero_image_upload_is_saved_and_shown_on_homepage(self):
        csrf = self.login_admin()
        image_bytes = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/cXcAAAAASUVORK5CYII="
        )
        response = self.client.post(
            "/admin/api/hero-image",
            data={"image": (io.BytesIO(image_bytes), "hero.png")},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 200)
        image_url = response.get_json()["image_url"]
        filename = image_url.rsplit("/", 1)[-1]
        asset_path = os.path.join(self.app.instance_path, "site-assets", filename)
        try:
            homepage = self.client.get("/").get_data(as_text=True)
            self.assertIn(f'src="{image_url}"', homepage)
        finally:
            os.remove(asset_path)

    def test_admin_can_upload_and_serve_a_logo_image(self):
        csrf = self.login_admin()
        image_bytes = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/cXcAAAAASUVORK5CYII="
        )
        response = self.client.post(
            "/admin/api/site-logo",
            data={"logo": (io.BytesIO(image_bytes), "workshop.png")},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 200)
        logo_url = response.get_json()["logo_url"]
        homepage = self.client.get("/")
        self.assertIn(f'src="{logo_url}"'.encode(), homepage.data)
        booking_page = self.client.get("/book")
        self.assertIn(f'src="{logo_url}"'.encode(), booking_page.data)
        filename = logo_url.rsplit("/", 1)[-1]
        asset_path = os.path.join(self.app.instance_path, "site-assets", filename)
        served_image = None
        try:
            served_image = self.client.get(logo_url)
            self.assertEqual(served_image.status_code, 200)
            self.assertEqual(served_image.data, image_bytes)
            self.assertEqual(served_image.mimetype, "image/png")
        finally:
            if served_image is not None:
                served_image.close()
            os.remove(asset_path)

    def test_homepage_shows_configured_google_map(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn('src="https://www.google.com/maps/embed?', html)
        self.assertIn("!2d78.1000050174438!3d10.446237399999996", html)
        self.assertIn(
            'href="https://www.google.com/maps/dir/?api=1&amp;destination=10.4462374%2C78.1021937&amp;destination_place_id=ChIJRZqx23cHqjsRrBKTJK7w5hs"',
            html,
        )

    def test_homepage_scroll_video_is_rendered_and_served(self):
        homepage = self.client.get("/")
        self.assertIn(b'class="scroll-background-video"', homepage.data)
        self.assertIn(b'src="/muthubg/muthubg.mp4"', homepage.data)

        video = self.client.get("/muthubg/muthubg.mp4", buffered=False)
        try:
            self.assertEqual(video.status_code, 200)
            self.assertEqual(video.mimetype, "video/mp4")
            self.assertEqual(video.headers.get("Accept-Ranges"), "bytes")
        finally:
            video.close()

    def test_homepage_language_selector_renders_tamil_and_kannada(self):
        english = self.client.get("/")
        tamil = self.client.get("/?lang=ta")
        kannada = self.client.get("/?lang=kn")
        self.assertIn(b'lang="en-IN"', english.data)
        self.assertIn(b'lang="ta-IN"', tamil.data)
        self.assertIn("துல்லியமான சக்கரச் சீரமைப்பு".encode(), tamil.data)
        self.assertIn(b"Thulliyamaana sakkara seeramaippu", tamil.data)
        self.assertIn(
            b"Vadamadhuraiyil 3D sakkara seeramaippu, vaaganak kazhuvudhal matrum "
            b"panchar pazhudhu paarppu sevaigal.",
            tamil.data,
        )
        self.assertIn(
            b"Dhinamum payanpaduthum bikegalai udal pagudhiyilirundhu sakkarangal varai "
            b"gavanamaaga suththam seigirom.",
            tamil.data,
        )
        self.assertIn("ನಿಖರವಾದ ವೀಲ್ ಅಲೈನ್‌ಮೆಂಟ್".encode(), kannada.data)

    def test_homepage_shows_workshop_gallery_without_text_panel(self):
        response = self.client.get("/")
        html = response.get_data(as_text=True)
        self.assertIn('section class="workshop-gallery" id="about"', html)
        self.assertIn("photo-1486262715619-67b85e0b08d3", html)
        self.assertIn("photo-1558981806-ec527fa84c39", html)
        self.assertIn("photo-1503376780353-7e6692767b70", html)
        self.assertNotIn('class="workshop-copy"', html)
        self.assertNotIn("The Muthu difference", html)

    def test_customer_can_track_recent_bookings_by_phone(self):
        created = self.book()
        self.assertEqual(created.status_code, 201)
        tracking_page = self.client.get("/track")
        self.assertEqual(tracking_page.status_code, 200)
        self.assertIn(b"Track your booking", tracking_page.data)

        response = self.client.post(
            "/api/bookings/track", json={"phone": "+91 (72006) 93638"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        result = response.get_json()["bookings"]
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["booking_id"], created.get_json()["booking_id"])
        self.assertEqual(result[0]["status"], "pending")
        self.assertIsNone(result[0]["amount"])
        self.assertNotIn("phone", result[0])
        self.assertNotIn("notes", result[0])

        invalid = self.client.post(
            "/api/bookings/track", json={"phone": "not a phone"}
        )
        self.assertEqual(invalid.status_code, 422)

    def test_customer_tracking_shows_configured_order_price(self):
        with self.app.app_context():
            service = db.session.query(Service).filter_by(slug="car-washing").one()
            service.base_price = 1450
            db.session.commit()

        created = self.book()
        self.assertEqual(created.status_code, 201)
        response = self.client.post(
            "/api/bookings/track", json={"phone": "7200693638"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["bookings"][0]["amount"], 1450.0)

    def test_monthly_report_handles_recorded_income(self):
        created = self.book()
        reference = created.get_json()["booking_id"]
        csrf = self.login_admin()

        response = self.client.patch(
            f"/admin/api/bookings/{reference}",
            json={"amount": "625.50"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 200)
        response = self.client.patch(
            f"/admin/api/bookings/{reference}",
            json={"status": "completed"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 200)

        report = self.client.get("/admin/reports")
        self.assertEqual(report.status_code, 200)
        html = report.get_data(as_text=True)
        self.assertIn('"daily_values": [625.5]', html)
        self.assertIn('"service_labels": ["Car Washing"]', html)

    def test_monthly_report_groups_income_by_appointment_month(self):
        appointment_date = (
            date.today().replace(day=1) + timedelta(days=32)
        ).replace(day=15)
        with self.app.app_context():
            service = db.session.query(Service).filter_by(slug="car-washing").one()
            booking = Booking(
                booking_id="MWA-NEXT2027",
                phone="7200693638",
                service_id=service.id,
                booking_date=appointment_date,
                booking_time=datetime.strptime("10:00", "%H:%M").time(),
                amount="900.00",
                status="completed",
            )
            db.session.add(booking)
            db.session.flush()
            db.session.add(
                Income(
                    booking=booking,
                    amount=booking.amount,
                    description="Car Washing",
                    received_at=datetime.now().astimezone(),
                )
            )
            db.session.commit()

        self.login_admin()
        appointment_month = self.client.get(
            f"/admin/reports?year={appointment_date.year}&month={appointment_date.month}"
        )
        self.assertEqual(appointment_month.status_code, 200)
        self.assertIn("₹900.00".encode(), appointment_month.data)
        csv_report = self.client.get(
            "/admin/reports/export.csv"
            f"?year={appointment_date.year}&month={appointment_date.month}"
        )
        self.assertEqual(csv_report.status_code, 200)
        self.assertIn(
            f"Income,{appointment_date.isoformat()},MWA-NEXT2027".encode(),
            csv_report.data,
        )

        received_month = self.client.get(
            f"/admin/reports?year={date.today().year}&month={date.today().month}"
        )
        self.assertEqual(received_month.status_code, 200)
        self.assertNotIn("₹900.00".encode(), received_month.data)

    def test_monthly_report_year_selector_includes_years_with_bookings(self):
        future_year = date.today().year + 5
        with self.app.app_context():
            service = db.session.query(Service).filter_by(slug="car-washing").one()
            db.session.add(
                Booking(
                    booking_id="MWA-FUTURE35",
                    phone="7200693638",
                    service_id=service.id,
                    booking_date=date(future_year, 1, 15),
                    booking_time=datetime.strptime("10:00", "%H:%M").time(),
                    amount="850.00",
                    status="pending",
                )
            )
            db.session.commit()

        self.login_admin()
        report = self.client.get(f"/admin/reports?year={future_year}&month=1")
        self.assertEqual(report.status_code, 200)
        self.assertIn(
            f'<option value="{future_year}" selected>'.encode(), report.data
        )

    def test_monthly_report_year_selector_includes_year_2100(self):
        self.login_admin()
        report = self.client.get("/admin/reports?year=2100&month=1")

        self.assertEqual(report.status_code, 200)
        self.assertIn(b'<option value="2100" selected>2100</option>', report.data)

    def test_monthly_report_charts_booking_amount_for_future_month(self):
        next_month = (date.today().replace(day=1) + timedelta(days=32)).replace(day=1)
        appointment_date = next_month.replace(day=15)
        with self.app.app_context():
            service = db.session.query(Service).filter_by(slug="car-washing").one()
            db.session.add(
                Booking(
                    booking_id="MWA-NEXT123",
                    phone="7200693638",
                    service_id=service.id,
                    booking_date=appointment_date,
                    booking_time=datetime.strptime("10:00", "%H:%M").time(),
                    amount="850.00",
                    status="pending",
                )
            )
            db.session.commit()

        self.login_admin()
        report = self.client.get(
            f"/admin/reports?year={next_month.year}&month={next_month.month}"
        )
        self.assertEqual(report.status_code, 200)
        html = report.get_data(as_text=True)
        self.assertIn(f'"daily_labels": ["{appointment_date.isoformat()}"]', html)
        self.assertIn('"daily_values": [850.0]', html)
        self.assertIn('"service_labels": ["Car Washing"]', html)
        self.assertIn('"service_values": [850.0]', html)

    def test_monthly_report_year_selector_includes_2001(self):
        self.login_admin()
        report = self.client.get("/admin/reports?year=2001&month=1")

        self.assertEqual(report.status_code, 200)
        html = report.get_data(as_text=True)
        self.assertIn('<select name="year">', html)
        self.assertIn('<option value="2001" selected>2001</option>', html)
        self.assertLess(
            html.index(f'<option value="{date.today().year + 1}" '),
            html.index('<option value="2001" selected>'),
        )

    def test_monthly_exports_include_income_and_expenses(self):
        csrf = self.login_admin()
        expense = self.client.post(
            "/admin/api/expenses",
            json={
                "description": "Tyre shop supplies",
                "category": "Workshop",
                "date": date.today().isoformat(),
                "amount": "125.75",
            },
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(expense.status_code, 201)

        created = self.book()
        reference = created.get_json()["booking_id"]
        self.client.patch(
            f"/admin/api/bookings/{reference}",
            json={"amount": "625.50"},
            headers={"X-CSRF-Token": csrf},
        )
        self.client.patch(
            f"/admin/api/bookings/{reference}",
            json={"status": "completed"},
            headers={"X-CSRF-Token": csrf},
        )

        csv_report = self.client.get("/admin/reports/export.csv")
        self.assertEqual(csv_report.status_code, 200)
        csv_text = csv_report.get_data(as_text=True)
        self.assertIn("Income", csv_text)
        self.assertIn("Expense", csv_text)
        self.assertIn("Tyre shop supplies", csv_text)
        self.assertIn("125.75", csv_text)
        self.assertIn("Net profit", csv_text)

        pdf_report = self.client.get("/admin/reports/export.pdf")
        self.assertEqual(pdf_report.status_code, 200)
        self.assertEqual(pdf_report.mimetype, "application/pdf")
        self.assertTrue(pdf_report.data.startswith(b"%PDF"))

        report = self.client.get("/admin/reports")
        report_html = report.get_data(as_text=True)
        self.assertIn('"category_labels": ["Workshop"]', report_html)
        self.assertIn('"category_values": [125.75]', report_html)

    def test_admin_password_recovery_supports_resend_https_api(self):
        from unittest.mock import MagicMock, patch

        self.app.config.update(
            ADMIN_RECOVERY_EMAIL="parthalogesh0@gmail.com",
            RESEND_API_KEY="re_test_key",
            SMTP_HOST="",
            SMTP_FROM_EMAIL="",
        )
        csrf = self.csrf_token_for("/admin/forgot-password")

        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.__enter__.return_value = mock_response
        mock_response.__exit__.return_value = False

        with patch("urllib.request.urlopen", return_value=mock_response) as mock_urlopen:
            response = self.client.post(
                "/admin/forgot-password",
                data={"csrf_token": csrf},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/reset-password", response.headers["Location"])
        mock_urlopen.assert_called_once()
        request_obj = mock_urlopen.call_args[0][0]
        self.assertEqual(request_obj.full_url, "https://api.resend.com/emails")


if __name__ == "__main__":
    unittest.main()
