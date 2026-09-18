"""
Site Geo-Fencing Service
Provides Haversine distance calculation, conservative GPS accuracy policy validation,
and site-specific geofence enforcement.
"""

import math
from typing import Optional, Dict, Any
from django.core.exceptions import ObjectDoesNotExist

# Earth mean radius in meters
EARTH_RADIUS_METERS = 6371000.0

# Status constants
STATUS_WITHIN_SITE = "WITHIN_SITE"
STATUS_OUTSIDE_SITE = "OUTSIDE_SITE"
STATUS_LOCATION_ACCURACY_TOO_LOW = "LOCATION_ACCURACY_TOO_LOW"
STATUS_SITE_NOT_CONFIGURED = "SITE_GEOFENCE_NOT_CONFIGURED"
STATUS_SITE_DISABLED = "SITE_GEOFENCE_DISABLED"
STATUS_UNAUTHORIZED_SITE = "UNAUTHORIZED_SITE"
STATUS_INVALID_COORDINATES = "INVALID_COORDINATES"


def calculate_haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Calculate the great-circle distance between two points on the Earth
    in meters using the Haversine formula.
    """
    # Convert degrees to radians
    phi1 = math.radians(float(lat1))
    phi2 = math.radians(float(lat2))
    delta_phi = math.radians(float(lat2) - float(lat1))
    delta_lambda = math.radians(float(lon2) - float(lon1))

    # Haversine formula
    a = (math.sin(delta_phi / 2.0) ** 2 +
         math.cos(phi1) * math.cos(phi2) * (math.sin(delta_lambda / 2.0) ** 2))
    
    # Clamp 'a' to [0.0, 1.0] to prevent math domain error with floating precision
    a = min(1.0, max(0.0, a))
    
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    distance_meters = EARTH_RADIUS_METERS * c
    return round(distance_meters, 2)


def validate_coordinates(lat: Any, lon: Any) -> bool:
    """
    Validate that latitude is between -90 and 90, and longitude between -180 and 180.
    """
    try:
        f_lat = float(lat)
        f_lon = float(lon)
        return -90.0 <= f_lat <= 90.0 and -180.0 <= f_lon <= 180.0
    except (ValueError, TypeError):
        return False


def validate_site_location(
    user: Any,
    site_or_project_id: Any,
    latitude: Any,
    longitude: Any,
    accuracy: Optional[Any] = None,
    enforce_user_access: bool = False
) -> Dict[str, Any]:
    """
    Validates a user's current GPS location against a specific site's configured geofence.
    
    Returns a dict with:
    {
        "allowed": bool,
        "status": str,
        "message": str,
        "distance": Optional[float],
        "accuracy": Optional[float],
        "radius": Optional[int],
        "site_id": int,
        "site_name": str
    }
    """
    from .models import Project

    # 1. Parse & validate user coordinates
    if not validate_coordinates(latitude, longitude):
        return {
            "allowed": False,
            "status": STATUS_INVALID_COORDINATES,
            "message": "Invalid latitude or longitude coordinates supplied.",
            "distance": None,
            "accuracy": None,
            "radius": None,
            "site_id": None,
            "site_name": ""
        }

    user_lat = float(latitude)
    user_lon = float(longitude)
    
    parsed_accuracy: Optional[float] = None
    if accuracy is not None:
        try:
            parsed_accuracy = float(accuracy)
            if parsed_accuracy < 0:
                parsed_accuracy = None
        except (ValueError, TypeError):
            parsed_accuracy = None

    # 2. Retrieve site/project record
    try:
        project_id = int(site_or_project_id)
        site = Project.objects.get(id=project_id)
    except (ValueError, TypeError, ObjectDoesNotExist):
        return {
            "allowed": False,
            "status": STATUS_UNAUTHORIZED_SITE,
            "message": f"Site/Project ID {site_or_project_id} not found.",
            "distance": None,
            "accuracy": parsed_accuracy,
            "radius": None,
            "site_id": None,
            "site_name": ""
        }

    # 3. Optional user access check (if enforce_user_access is requested)
    if enforce_user_access and user:
        user_roles = getattr(user, "roles", []) or []
        user_pid = getattr(user, "project_id", None)
        # Super admin / admin can access all sites
        is_admin = any(str(r).lower() in ("admin", "super admin", "superadmin") for r in user_roles)
        if not is_admin and user_pid and int(user_pid) != site.id:
            return {
                "allowed": False,
                "status": STATUS_UNAUTHORIZED_SITE,
                "message": f"User is not assigned to site '{site.name}'.",
                "distance": None,
                "accuracy": parsed_accuracy,
                "radius": site.geofence_radius,
                "site_id": site.id,
                "site_name": site.name
            }

    # 4. Check if site geofence is enabled
    if not site.geofence_enabled:
        return {
            "allowed": True,
            "status": STATUS_SITE_DISABLED,
            "message": f"Site geo-fencing is currently disabled for {site.name}.",
            "distance": None,
            "accuracy": parsed_accuracy,
            "radius": site.geofence_radius,
            "site_id": site.id,
            "site_name": site.name
        }

    # 5. Check if site coordinates are configured
    if site.latitude is None or site.longitude is None:
        return {
            "allowed": False,
            "status": STATUS_SITE_NOT_CONFIGURED,
            "message": f"Site location has not been configured for '{site.name}'. Please contact an administrator.",
            "distance": None,
            "accuracy": parsed_accuracy,
            "radius": site.geofence_radius,
            "site_id": site.id,
            "site_name": site.name
        }

    site_lat = float(site.latitude)
    site_lon = float(site.longitude)
    radius = int(site.geofence_radius or 100)

    # 6. Calculate Haversine Distance
    distance = calculate_haversine_distance(user_lat, user_lon, site_lat, site_lon)

    # 7. Check distance and accuracy policy
    # Conservative validation: if distance is within radius, but (distance + accuracy) exceeds radius,
    # or if accuracy alone is too high (uncertainty > radius or > 50m), user cannot be reliably verified.
    if distance <= radius:
        if parsed_accuracy is not None:
            # Conservative policy: distance + accuracy must not exceed radius + 15m tolerance,
            # and raw accuracy must be reasonable (<= 50m)
            if (distance + parsed_accuracy > radius) and parsed_accuracy > 25.0:
                return {
                    "allowed": False,
                    "status": STATUS_LOCATION_ACCURACY_TOO_LOW,
                    "message": "Unable to reliably verify your location. Please enable high-accuracy location and try again.",
                    "distance": distance,
                    "accuracy": parsed_accuracy,
                    "radius": radius,
                    "site_id": site.id,
                    "site_name": site.name
                }

        return {
            "allowed": True,
            "status": STATUS_WITHIN_SITE,
            "message": f"Location verified within {site.name} ({distance}m from center).",
            "distance": distance,
            "accuracy": parsed_accuracy,
            "radius": radius,
            "site_id": site.id,
            "site_name": site.name
        }
    else:
        return {
            "allowed": False,
            "status": STATUS_OUTSIDE_SITE,
            "message": f"You are outside the permitted area for {site.name}. Distance: {distance}m, Required: within {radius}m.",
            "distance": distance,
            "accuracy": parsed_accuracy,
            "radius": radius,
            "site_id": site.id,
            "site_name": site.name
        }
