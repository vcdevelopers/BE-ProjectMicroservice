"""
Unit tests for Phase 2: Geo-Fence REST APIs & Admin Security
"""

from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework import status
from projects.models import Project
from projects.authentication import JWTProxyUser


class GeoFenceAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()

        # Admin user
        self.admin_user = JWTProxyUser(
            user_id=1,
            username="admin_user",
            roles=["Admin"],
        )
        self.admin_user.is_authenticated = True

        # Non-admin user (Maker)
        self.maker_user = JWTProxyUser(
            user_id=2,
            username="maker_user",
            roles=["Maker"],
        )
        self.maker_user.is_authenticated = True

        # Create test project
        self.nest = Project.objects.create(
            name="Arkade Nest",
            organization_id=196,
            created_by=1,
            latitude=19.18500000,
            longitude=72.84500000,
            geofence_radius=100,
            geofence_enabled=True,
        )

        self.eden = Project.objects.create(
            name="Arkade Eden",
            organization_id=196,
            created_by=1,
            latitude=None,
            longitude=None,
            geofence_radius=100,
            geofence_enabled=True,
        )

    def test_get_site_geofence(self):
        """GET /projects/{id}/geofence/ returns site geofence data."""
        self.client.force_authenticate(user=self.maker_user)
        response = self.client.get(f"/projects/{self.nest.id}/geofence/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["id"], self.nest.id)
        self.assertEqual(data["name"], "Arkade Nest")
        self.assertEqual(float(data["latitude"]), 19.18500000)
        self.assertEqual(float(data["longitude"]), 72.84500000)
        self.assertEqual(data["geofence_radius"], 100)
        self.assertTrue(data["geofence_enabled"])
        self.assertTrue(data["is_geofence_configured"])
        self.assertEqual(data["status"], "GEOFENCE_ENABLED")

    def test_get_unconfigured_site_geofence(self):
        """GET /projects/{id}/geofence/ on unconfigured site returns LOCATION_NOT_CONFIGURED status."""
        self.client.force_authenticate(user=self.maker_user)
        response = self.client.get(f"/projects/{self.eden.id}/geofence/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertFalse(data["is_geofence_configured"])
        self.assertEqual(data["status"], "LOCATION_NOT_CONFIGURED")
        self.assertIsNone(data["latitude"])
        self.assertIsNone(data["longitude"])

    def test_non_admin_cannot_update_geofence(self):
        """Non-admin user attempting PUT /projects/{id}/geofence/ receives 403 Forbidden."""
        self.client.force_authenticate(user=self.maker_user)
        payload = {
            "latitude": 19.18600000,
            "longitude": 72.84600000,
            "geofence_radius": 150,
        }
        response = self.client.put(f"/projects/{self.nest.id}/geofence/", data=payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        # Verify DB was NOT updated
        self.nest.refresh_from_db()
        self.assertEqual(float(self.nest.latitude), 19.18500000)

    def test_admin_can_update_geofence(self):
        """Admin user can successfully update site geofence."""
        self.client.force_authenticate(user=self.admin_user)
        payload = {
            "latitude": 19.19000000,
            "longitude": 72.85000000,
            "geofence_radius": 120,
            "geofence_enabled": True,
        }
        response = self.client.put(f"/projects/{self.nest.id}/geofence/", data=payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(float(data["latitude"]), 19.19000000)
        self.assertEqual(float(data["longitude"]), 72.85000000)
        self.assertEqual(data["geofence_radius"], 120)

        # Verify DB persistence
        self.nest.refresh_from_db()
        self.assertEqual(float(self.nest.latitude), 19.19000000)
        self.assertEqual(float(self.nest.longitude), 72.85000000)
        self.assertEqual(self.nest.geofence_radius, 120)

    def test_safety_admin_with_client_token_can_update_geofence(self):
        """User with Safety.Admin / is_client=True (empty roles list) can update site geofence without 403."""
        safety_admin = JWTProxyUser(
            user_id=1136,
            username="Safety.Admin",
            email="SafetyAdmin@gmail.com",
            is_client=True,
            user_type="INTERNAL",
            has_access=True,
            roles=[],
        )
        self.client.force_authenticate(user=safety_admin)
        payload = {
            "latitude": 19.17866277,
            "longitude": 72.83471670,
            "geofence_radius": 100,
            "geofence_enabled": True,
        }
        response = self.client.put(f"/projects/{self.nest.id}/geofence/", data=payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(float(data["latitude"]), 19.17866277)
        self.assertEqual(float(data["longitude"]), 72.83471670)

    def test_reject_invalid_radius(self):
        """Reject radius <= 0 or > 5000."""
        self.client.force_authenticate(user=self.admin_user)
        # Radius 0
        response = self.client.put(f"/projects/{self.nest.id}/geofence/", data={"geofence_radius": 0}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        # Radius negative
        response = self.client.put(f"/projects/{self.nest.id}/geofence/", data={"geofence_radius": -100}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        # Radius unreasonably large
        response = self.client.put(f"/projects/{self.nest.id}/geofence/", data={"geofence_radius": 99999}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_reject_invalid_coordinates(self):
        """Reject latitude outside [-90, 90] or longitude outside [-180, 180]."""
        self.client.force_authenticate(user=self.admin_user)
        response = self.client.put(f"/projects/{self.nest.id}/geofence/", data={"latitude": 95.0}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_update_geofence_with_more_than_11_digits_coordinates(self):
        """Coordinates with more than 11 digits (e.g., 16-17 digits) are accepted without max_digits errors."""
        self.client.force_authenticate(user=self.admin_user)
        payload = {
            "latitude": 19.166437267087613,
            "longitude": 72.94159258129282,
            "geofence_radius": 200,
            "geofence_enabled": True,
        }
        response = self.client.put(f"/projects/{self.nest.id}/geofence/", data=payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertAlmostEqual(float(data["latitude"]), 19.166437267087613, places=12)
        self.assertAlmostEqual(float(data["longitude"]), 72.94159258129282, places=12)

        self.nest.refresh_from_db()
        self.assertAlmostEqual(float(self.nest.latitude), 19.166437267087613, places=12)
        self.assertAlmostEqual(float(self.nest.longitude), 72.94159258129282, places=12)
        self.assertEqual(self.nest.geofence_radius, 200)

    def test_update_geofence_with_ultra_high_precision_quantizes_gracefully(self):
        """Coordinates with 25+ digits string inputs gracefully quantize without max_digits errors."""
        self.client.force_authenticate(user=self.admin_user)
        payload = {
            "latitude": "19.16643726708761345678901234",
            "longitude": "72.94159258129282012345678901",
            "geofence_radius": 250,
            "geofence_enabled": True,
        }
        response = self.client.put(f"/projects/{self.nest.id}/geofence/", data=payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertAlmostEqual(float(data["latitude"]), 19.166437267087613, places=12)
        self.assertAlmostEqual(float(data["longitude"]), 72.94159258129282, places=12)

    def test_geofence_overview_endpoint(self):
        """GET /projects/geofence-overview/ returns list of all sites with geofence info."""
        self.client.force_authenticate(user=self.admin_user)
        response = self.client.get("/projects/geofence-overview/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertTrue(len(data) >= 2)
        site_names = [s["name"] for s in data]
        self.assertIn("Arkade Nest", site_names)
        self.assertIn("Arkade Eden", site_names)

    def test_validate_location_endpoint_allowed(self):
        """POST /projects/{id}/validate-location/ returns allowed: True when user is within fence."""
        self.client.force_authenticate(user=self.admin_user)
        payload = {
            "latitude": 19.18500000,
            "longitude": 72.84500000,
            "accuracy": 8.0
        }
        response = self.client.post(f"/projects/{self.nest.id}/validate-location/", data=payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertTrue(data["allowed"])
        self.assertEqual(data["status"], "WITHIN_SITE")
        self.assertEqual(data["distance"], 0.0)

    def test_validate_location_endpoint_rejected_outside(self):
        """POST /projects/{id}/validate-location/ returns allowed: False when user is outside."""
        self.client.force_authenticate(user=self.admin_user)
        payload = {
            "latitude": 19.20000000,
            "longitude": 72.84500000,
            "accuracy": 8.0
        }
        response = self.client.post(f"/projects/{self.nest.id}/validate-location/", data=payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertFalse(data["allowed"])
        self.assertEqual(data["status"], "OUTSIDE_SITE")

    def test_validate_location_missing_coordinates(self):
        """Missing coordinates returns 400 Bad Request."""
        self.client.force_authenticate(user=self.admin_user)
        response = self.client.post(f"/projects/{self.nest.id}/validate-location/", data={}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
