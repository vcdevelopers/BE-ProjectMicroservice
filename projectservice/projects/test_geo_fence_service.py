"""
Unit tests for Phase 1: Geo-Fence Service and Haversine Distance
"""

import math
from django.test import TestCase
from projects.models import Project
from projects.geo_fence_service import (
    calculate_haversine_distance,
    validate_coordinates,
    validate_site_location,
    STATUS_WITHIN_SITE,
    STATUS_OUTSIDE_SITE,
    STATUS_LOCATION_ACCURACY_TOO_LOW,
    STATUS_SITE_NOT_CONFIGURED,
    STATUS_SITE_DISABLED,
    STATUS_UNAUTHORIZED_SITE,
    STATUS_INVALID_COORDINATES,
)


class GeoFenceServiceTests(TestCase):
    def setUp(self):
        # Create test project records representing independent sites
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
            latitude=19.22000000,
            longitude=72.86000000,
            geofence_radius=100,
            geofence_enabled=True,
        )

        self.unconfigured_site = Project.objects.create(
            name="Arkade Pearl",
            organization_id=196,
            created_by=1,
            latitude=None,
            longitude=None,
            geofence_radius=100,
            geofence_enabled=True,
        )

        self.disabled_site = Project.objects.create(
            name="Arkade Sapphire",
            organization_id=196,
            created_by=1,
            latitude=19.15000000,
            longitude=72.83000000,
            geofence_radius=100,
            geofence_enabled=False,
        )

    def test_haversine_distance_same_coordinates(self):
        """Distance between identical coordinates must be 0 meters."""
        dist = calculate_haversine_distance(19.185, 72.845, 19.185, 72.845)
        self.assertEqual(dist, 0.0)

    def test_haversine_distance_known_points(self):
        """Verify Haversine formula against known coordinates."""
        # Approx 111km per latitude degree
        dist = calculate_haversine_distance(19.0, 72.0, 20.0, 72.0)
        self.assertTrue(110000 <= dist <= 112000)

        # Small offset (~111 meters for 0.001 deg lat)
        dist_small = calculate_haversine_distance(19.185000, 72.845000, 19.185900, 72.845000)
        self.assertTrue(90.0 <= dist_small <= 110.0)

    def test_validate_coordinates(self):
        self.assertTrue(validate_coordinates(19.185, 72.845))
        self.assertTrue(validate_coordinates("19.185", "72.845"))
        self.assertFalse(validate_coordinates(91.0, 72.0))
        self.assertFalse(validate_coordinates(-95.0, 72.0))
        self.assertFalse(validate_coordinates(19.0, 185.0))
        self.assertFalse(validate_coordinates("invalid", "coordinates"))

    def test_user_at_exact_center_allowed(self):
        """Distance = 0m -> ALLOW (WITHIN_SITE)."""
        res = validate_site_location(
            user=None,
            site_or_project_id=self.nest.id,
            latitude=19.18500000,
            longitude=72.84500000,
            accuracy=5.0
        )
        self.assertTrue(res["allowed"])
        self.assertEqual(res["status"], STATUS_WITHIN_SITE)
        self.assertEqual(res["distance"], 0.0)

    def test_user_within_fence_allowed(self):
        """Distance approx 60m with good accuracy 8m -> ALLOW (WITHIN_SITE)."""
        # 0.0005 deg latitude offset is roughly 55.6 meters
        res = validate_site_location(
            user=None,
            site_or_project_id=self.nest.id,
            latitude=19.18550000,
            longitude=72.84500000,
            accuracy=8.0
        )
        self.assertTrue(res["allowed"])
        self.assertEqual(res["status"], STATUS_WITHIN_SITE)
        self.assertTrue(res["distance"] < 100)

    def test_user_within_fence_but_poor_accuracy_rejected(self):
        """Distance = 85m, Accuracy = 30m, Radius = 100m -> 85 + 30 = 115m -> REJECT (LOCATION_ACCURACY_TOO_LOW)."""
        # approx 80m away
        res = validate_site_location(
            user=None,
            site_or_project_id=self.nest.id,
            latitude=19.18572000,
            longitude=72.84500000,
            accuracy=30.0
        )
        self.assertFalse(res["allowed"])
        self.assertEqual(res["status"], STATUS_LOCATION_ACCURACY_TOO_LOW)

    def test_user_outside_fence_rejected(self):
        """Distance approx 250m -> REJECT (OUTSIDE_SITE)."""
        # 0.0025 deg offset is approx 278 meters
        res = validate_site_location(
            user=None,
            site_or_project_id=self.nest.id,
            latitude=19.18750000,
            longitude=72.84500000,
            accuracy=5.0
        )
        self.assertFalse(res["allowed"])
        self.assertEqual(res["status"], STATUS_OUTSIDE_SITE)
        self.assertTrue(res["distance"] > 100)

    def test_unconfigured_site_rejected(self):
        """Site with null coordinates -> REJECT (SITE_GEOFENCE_NOT_CONFIGURED)."""
        res = validate_site_location(
            user=None,
            site_or_project_id=self.unconfigured_site.id,
            latitude=19.18500000,
            longitude=72.84500000,
            accuracy=5.0
        )
        self.assertFalse(res["allowed"])
        self.assertEqual(res["status"], STATUS_SITE_NOT_CONFIGURED)

    def test_disabled_site_allowed_with_disabled_status(self):
        """Site with geofence disabled -> ALLOW with SITE_GEOFENCE_DISABLED."""
        res = validate_site_location(
            user=None,
            site_or_project_id=self.disabled_site.id,
            latitude=19.18500000,
            longitude=72.84500000,
            accuracy=5.0
        )
        self.assertTrue(res["allowed"])
        self.assertEqual(res["status"], STATUS_SITE_DISABLED)

    def test_invalid_site_id_rejected(self):
        """Non-existent site ID -> REJECT (UNAUTHORIZED_SITE)."""
        res = validate_site_location(
            user=None,
            site_or_project_id=999999,
            latitude=19.18500000,
            longitude=72.84500000,
            accuracy=5.0
        )
        self.assertFalse(res["allowed"])
        self.assertEqual(res["status"], STATUS_UNAUTHORIZED_SITE)

    def test_site_isolation_eden_user_cannot_act_on_nest(self):
        """User physically at Arkade Eden attempting an action for Arkade Nest must be rejected."""
        # User is at Arkade Eden coordinates
        eden_lat = self.eden.latitude
        eden_lon = self.eden.longitude

        # Validate against Arkade Nest
        res = validate_site_location(
            user=None,
            site_or_project_id=self.nest.id,
            latitude=eden_lat,
            longitude=eden_lon,
            accuracy=5.0
        )
        self.assertFalse(res["allowed"])
        self.assertEqual(res["status"], STATUS_OUTSIDE_SITE)
        # The distance between Eden and Nest is several kilometers
        self.assertTrue(res["distance"] > 1000)
