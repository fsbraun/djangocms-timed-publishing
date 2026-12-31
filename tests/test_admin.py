from datetime import timedelta
from unittest.mock import Mock

import pytest

from django.http import HttpResponseForbidden
from django.test import Client, override_settings

from cms.utils.urlutils import admin_reverse
from djangocms_versioning.constants import DRAFT, PUBLISHED
from djangocms_versioning.models import Version

from djangocms_timed_publishing.cms_config import patch_publish_view
from djangocms_timed_publishing.models import TimedPublishingInterval


@pytest.mark.django_db
class TestAdmin:
    def test_publish_raises_error_if_not_get_or_post(self, client, admin_user, page_content):
        version = page_content.versions.first()
        url = admin_reverse("djangocms_versioning_pagecontentversion_timed_publish", args=(version.pk,))
        client.login(username=admin_user.username, password='admin123')
        response = client.put(url)
        content = response.content.decode()

        assert content == "This view only supports GET or POST method."
        assert page_content.versions.first().state == DRAFT

    def test_publish_renders_form_on_get(self, client, admin_user, page_content):
        version = page_content.versions.first()
        url = admin_reverse("djangocms_versioning_pagecontentversion_timed_publish", args=(version.pk,))
        client.login(username=admin_user.username, password='admin123')
        response = client.get(url)
        content = response.content.decode()

        assert "<form" in content
        assert "<b>Visible after</b>" in content
        assert "<b>Visible until</b>" in content

        assert page_content.versions.first().state == DRAFT  # Just showed the form, no state change

    def test_publish_renders_form_errors(self, client, admin_user, page_content):
        version = page_content.versions.first()
        url = admin_reverse("djangocms_versioning_pagecontentversion_timed_publish", args=(version.pk,))
        client.login(username=admin_user.username, password='admin123')
        response = client.post(url, data={
            "visibility_start_1": "this is not a date"
        })
        content = response.content.decode()
        assert (
            '<ul class="errorlist" id="id_visibility_start_error"><li>Enter a valid time.</li></ul>' in content or
            '<ul class="errorlist"><li>Enter a valid time.</li></ul>' in content  # Django 4.2
        )
        assert page_content.versions.first().state == DRAFT  # Error, no state change


    def test_publish_must_affect_future(self, client, admin_user, page_content, past_datetime):

        version = page_content.versions.first()
        url = admin_reverse("djangocms_versioning_pagecontentversion_timed_publish", args=(version.pk,))
        client.login(username=admin_user.username, password='admin123')
        data = {
            "visibility_start_0": past_datetime.date().isoformat(),
            "visibility_start_1": past_datetime.strftime("%H:%M"),
        }
        expected_error = "The date and time must be in the future."
        response = client.post(url, data=data)
        content = response.content.decode()

        assert page_content.versions.first().state == DRAFT  # Error, no state change

        assert (
            f'<ul class="errorlist" id="id_visibility_start_error"><li>{expected_error}</li></ul>' in content or
            f'<ul class="errorlist"><li>{expected_error}</li></ul>' in content  # Django 4.2
        )

    def test_invalid_timed_publishing_form_rerendered_with_errors(self, client, admin_user, page_content, future_datetime):
        """Test that invalid timed publishing form is rerendered with errors displayed."""
        version = page_content.versions.first()
        url = admin_reverse("djangocms_versioning_pagecontentversion_timed_publish", args=(version.pk,))
        client.login(username=admin_user.username, password='admin123')

        # Submit form with end date before start date (invalid - also in the past)
        invalid_end_datetime = future_datetime - timedelta(days=1)
        data = {
            "visibility_start_0": future_datetime.date().isoformat(),
            "visibility_start_1": future_datetime.strftime("%H:%M"),
            "visibility_end_0": invalid_end_datetime.date().isoformat(),
            "visibility_end_1": invalid_end_datetime.strftime("%H:%M"),
        }
        response = client.post(url, data=data)
        content = response.content.decode()

        # Should not redirect (status 200, not 302)
        assert response.status_code == 200

        # Form should be rerendered
        assert "<form" in content
        assert "<b>Visible after</b>" in content
        assert "<b>Visible until</b>" in content

        # Error message should be displayed (validates future first, then order)
        assert '<ul class="errorlist"' in content
        assert "Please correct the errors below" in content
        expected_error = "The date and time must be in the future."
        assert expected_error in content

        # Version should remain in DRAFT state
        assert page_content.versions.first().state == DRAFT

        # No visibility should be created
        assert not hasattr(page_content.versions.first(), "visibility") or not TimedPublishingInterval.objects.filter(version=version).exists()

    @pytest.mark.parametrize("action", ["publish", "timed_publish"])
    def test_publish_does_publish_without_form_data(self, client, admin_user, page_content, action):
        version = page_content.versions.first()
        url = admin_reverse(f"djangocms_versioning_pagecontentversion_{action}", args=(version.pk,))
        client.login(username=admin_user.username, password='admin123')
        client.post(url)

        assert page_content.versions.first().state == PUBLISHED
        assert not TimedPublishingInterval.objects.filter(version=version).exists()

    @override_settings(CMS_PAGE_CACHE=False)
    def test_blank_dates_clear_existing_interval_on_publish(self, client, admin_user, page_content, future_datetime):
        version = page_content.versions.first()
        TimedPublishingInterval.objects.create(version=version, start=future_datetime)
        client.force_login(admin_user)
        url = admin_reverse("djangocms_versioning_pagecontentversion_timed_publish", args=(version.pk,))

        client.post(url)

        assert page_content.versions.first().state == PUBLISHED
        assert not TimedPublishingInterval.objects.filter(version=version).exists()
        assert Client().get(page_content.page.get_absolute_url()).status_code == 200

    @pytest.mark.parametrize("existing_interval", [False, True])
    def test_publish_does_respect_form_data(
        self, client, admin_user, page_content, future_datetime, far_future_datetime, existing_interval
    ):
        version = page_content.versions.first()
        if existing_interval:
            interval = TimedPublishingInterval.objects.create(version=version, end=future_datetime)
        url = admin_reverse("djangocms_versioning_pagecontentversion_timed_publish", args=(version.pk,))
        client.login(username=admin_user.username, password='admin123')
        data = {
            "visibility_start_0": future_datetime.date().isoformat(),
            "visibility_start_1": future_datetime.strftime("%H:%M"),
            "visibility_end_0": far_future_datetime.date().isoformat(),
            "visibility_end_1": far_future_datetime.strftime("%H:%M"),
        }
        client.post(url, data=data)

        version = page_content.versions.first()
        assert version.state == PUBLISHED
        assert version.visibility.start == future_datetime.replace(second=0, microsecond=0)
        assert version.visibility.end == far_future_datetime.replace(second=0, microsecond=0)
        if existing_interval:
            assert version.visibility.pk == interval.pk

    def test_publish_forbidden_response_preserves_draft(self, request_factory, admin_user, page_content, future_datetime):
        version = page_content.versions.first()
        interval = TimedPublishingInterval.objects.create(version=version, start=future_datetime)
        admin = Mock()
        admin.get_object.return_value = version
        forbidden = HttpResponseForbidden()
        original_view = Mock(return_value=forbidden)
        request = request_factory.post("/", {
            "visibility_end_0": future_datetime.date().isoformat(),
            "visibility_end_1": future_datetime.strftime("%H:%M"),
        })

        request.user = admin_user
        response = patch_publish_view(original_view)(admin, request, str(version.pk))

        assert response is forbidden
        assert page_content.versions.first().state == DRAFT
        interval.refresh_from_db()
        assert interval.start == future_datetime

    @override_settings(DJANGOCMS_TIMED_PUBLISHING_BUTTON=True)
    def test_denied_editor_cannot_schedule_expiry(
        self, client, admin_user, page_content, future_datetime, monkeypatch
    ):
        version = page_content.versions.first()
        monkeypatch.setattr(Version, "has_publish_permission", lambda self, user: False)
        client.force_login(admin_user)
        url = admin_reverse("djangocms_versioning_pagecontentversion_timed_publish", args=(version.pk,))
        client.post(url, {
            "visibility_end_0": future_datetime.date().isoformat(),
            "visibility_end_1": future_datetime.strftime("%H:%M"),
        })

        assert page_content.versions.first().state == DRAFT
        assert not TimedPublishingInterval.objects.filter(version=version).exists()

    @override_settings(CMS_PAGE_CACHE=False)
    @pytest.mark.parametrize("published", [True, False])
    @pytest.mark.parametrize("existing_interval, blank_dates", [(False, False), (True, False), (True, True)])
    def test_refused_publish_preserves_visibility(
        self, client, user, admin_user, page_content, future_datetime, published, existing_interval, blank_dates
    ):
        version = page_content.versions.first()
        if published:
            version.publish(admin_user)
        intervals = TimedPublishingInterval.objects.filter(version=version)
        if existing_interval:
            TimedPublishingInterval.objects.create(version=version, end=future_datetime)
        before = list(intervals.values())
        if published:
            assert Client().get(page_content.page.get_absolute_url()).status_code == 200

        user.is_staff = True
        user.save()
        client.force_login(user)
        url = admin_reverse("djangocms_versioning_pagecontentversion_timed_publish", args=(version.pk,))
        data = {} if blank_dates else {
            "visibility_start_0": future_datetime.date().isoformat(),
            "visibility_start_1": future_datetime.strftime("%H:%M"),
        }
        response = client.post(url, data)

        assert response.status_code == 200
        assert page_content.versions.first().state == (PUBLISHED if published else DRAFT)
        assert list(intervals.values()) == before
        if published:
            assert Client().get(page_content.page.get_absolute_url()).status_code == 200

    def test_interval_failure_rolls_back_publish(self, client, admin_user, page_content, future_datetime, monkeypatch):
        version = page_content.versions.first()
        client.force_login(admin_user)
        url = admin_reverse("djangocms_versioning_pagecontentversion_timed_publish", args=(version.pk,))

        def fail_save(*args, **kwargs):
            raise RuntimeError("Interval save failed")

        monkeypatch.setattr(TimedPublishingInterval, "save", fail_save)
        with pytest.raises(RuntimeError, match="Interval save failed"):
            client.post(url, {
                "visibility_end_0": future_datetime.date().isoformat(),
                "visibility_end_1": future_datetime.strftime("%H:%M"),
            })

        assert page_content.versions.first().state == DRAFT
        assert not TimedPublishingInterval.objects.filter(version=version).exists()

    def test_publish_gracefully_handles_id_mismatch(self, client, admin_user, page_content, future_datetime, far_future_datetime):
        version = page_content.versions.first()
        url = admin_reverse("djangocms_versioning_pagecontentversion_timed_publish", args=(-version.pk,))
        client.login(username=admin_user.username, password='admin123')
        data = {
            "visibility_start_0": future_datetime.date().isoformat(),
            "visibility_start_1": future_datetime.strftime("%H:%M"),
            "visibility_end_0": far_future_datetime.date().isoformat(),
            "visibility_end_1": far_future_datetime.strftime("%H:%M"),
        }
        response = client.post(url, data=data)

        assert response.status_code == 302 or response.status_code == 301
        assert response.url == "/admin/"

        version = page_content.versions.first()
        assert version.state == DRAFT  # Should not change state due to ID mismatch
        assert not hasattr(version, "visibility")

    def test_changelist_view_state(self, client, admin_user, page_content, past_datetime, future_datetime):
        url = admin_reverse("djangocms_versioning_pagecontentversion_changelist") + f"?page={page_content.page.pk}"

        client.login(username=admin_user.username, password='admin123')
        response = client.get(url)
        content = response.content.decode()

        assert "Draft" in content

        version = page_content.versions.first()
        version.publish(admin_user)
        interval = TimedPublishingInterval.objects.create(
            version=version,
            start=future_datetime,
            end=future_datetime + timedelta(days=1)
        )

        client.login(username=admin_user.username, password='admin123')
        response = client.get(url)
        content = response.content.decode()

        assert "Pending" in content

        interval.start = past_datetime
        interval.save()
        assert "Published" in client.get(url).content.decode()

        interval.start = past_datetime - timedelta(days=1)
        interval.end = past_datetime
        interval.save()

        response = client.get(url)
        content = response.content.decode()

        assert "Expired" in content

