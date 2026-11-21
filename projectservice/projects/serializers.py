from rest_framework import serializers
from django.db.models import Q
from django.db import models
from .models import (
    Project, Purpose, Phase, Stage, Building, Level,
    Zone, Flattype, Flat,Subzone,Rooms,
    Category, CategoryLevel1, CategoryLevel2, CategoryLevel3,
    CategoryLevel4, CategoryLevel5, CategoryLevel6,TransferRule,AllPurpose, ClientPurpose
)

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
import requests

ORGANIZATION_SERVICE_URL = "http://127.0.0.1:8002/api/organizations/"
COMPANY_SERVICE_URL = "http://127.0.0.1:8002/api/companies/"
ENTITY_SERVICE_URL = "http://127.0.0.1:8002/api/entities/"
USER_SERVICE_URL = "http://127.0.0.1:8000/api/users/"




# projects/serializers.py
from rest_framework import serializers
from .models import (
    Schedule,
    SchedulePerson,
    ScheduleMapping,
    SCHEDULE_STATUS_CHOICES,
)


class ScheduleCreateItemSerializer(serializers.Serializer):
    project_id = serializers.IntegerField()
    purpose_id = serializers.IntegerField()
    phase_id   = serializers.IntegerField()
    stage_id   = serializers.IntegerField()

    start_date = serializers.DateField()
    end_date   = serializers.DateField()

    remind_before_days = serializers.IntegerField(min_value=0, required=False, default=0)
    is_active          = serializers.BooleanField(required=False, default=True)

    # NEW
    status          = serializers.ChoiceField(choices=[c[0] for c in SCHEDULE_STATUS_CHOICES], required=False, default="PENDING")
    rejected_by_id  = serializers.IntegerField(required=False, allow_null=True)

    # Assignees: list of user IDs
    assignees = serializers.ListField(
        child=serializers.IntegerField(),
        required=False,
        default=list,
    )

    # Arbitrary list of JSON mappings (each one is a dict)
    mappings = serializers.ListField(
        child=serializers.JSONField(),
        required=False,
        default=list,
    )

    def validate(self, data):
        if data.get("status") == "REJECTED" and not data.get("rejected_by_id"):
            raise serializers.ValidationError({"rejected_by_id": "required when status is REJECTED"})
        return data


class ScheduleBulkCreateSerializer(serializers.Serializer):
    """
    Accept either:
      { "schedule": {...one item...} }
    or
      { "schedules": [{...}, {...}] }
    """
    schedules = serializers.ListField(child=ScheduleCreateItemSerializer(), required=False)
    schedule  = ScheduleCreateItemSerializer(required=False)

    def validate(self, attrs):
        has_schedules = bool(attrs.get("schedules"))
        has_schedule  = bool(attrs.get("schedule"))
        if not has_schedules and not has_schedule:
            raise serializers.ValidationError("Provide either 'schedule' or 'schedules'.")
        if has_schedules and has_schedule:
            raise serializers.ValidationError("Use only one of 'schedule' or 'schedules'.")
        if has_schedule:
            attrs["schedules"] = [attrs.pop("schedule")]
        return attrs


# ---------- List/Detail serializers (for GET endpoints) ----------
class ScheduleAssigneeSerializer(serializers.ModelSerializer):
    class Meta:
        model = SchedulePerson
        fields = ["user_id", "is_active", "assigned_at"]


class ScheduleMappingSerializer(serializers.ModelSerializer):
    mapping = serializers.SerializerMethodField()

    class Meta:
        model = ScheduleMapping
        fields = ["mapping", "created_by", "created_at", "updated_at"]

    # ---- helpers (cached lookups to avoid N+1) ----
    def _get_cache(self, key):
        cache = self.context.setdefault("_map_cache", {})
        return cache.setdefault(key, {})

    def _get_building(self, bid):
        if not bid:
            return None
        cache = self._get_cache("building")
        if bid not in cache:
            cache[bid] = Building.objects.filter(id=bid).only("id", "name").first()
        return cache[bid]

    def _get_level(self, lid):
        if not lid:
            return None
        cache = self._get_cache("level")
        if lid not in cache:
            cache[lid] = Level.objects.filter(id=lid).only("id", "name").first()
        return cache[lid]

    def _get_flat(self, fid):
        if not fid:
            return None
        cache = self._get_cache("flat")
        if fid not in cache:
            cache[fid] = (
                Flat.objects
                .select_related("flattype")
                .only("id", "number", "flattype__type_name")
                .filter(id=fid)
                .first()
            )
        return cache[fid]

    # ---- main mapper ----
    def get_mapping(self, obj):
        raw = obj.mapping or {}
        scope = raw.get("scope", {}) or {}
        targets = raw.get("targets", []) or []

        # Enrich targets with flat_no and flat_type
        enriched_targets = []
        for t in targets:
            # tolerate various shapes; we care about flat_id
            flat_id = None
            if isinstance(t, dict):
                flat_id = t.get("flat_id")
            if not flat_id:
                enriched_targets.append(t)
                continue

            flat = self._get_flat(flat_id)
            item = {"flat_id": flat_id}
            if flat:
                item["flat_no"] = flat.number
                item["flat_type"] = getattr(getattr(flat, "flattype", None), "type_name", None)
            enriched_targets.append(item)

        # Compose friendly batch label: "Tower 1 - Floor 1 (N)"
        building = self._get_building(scope.get("building_id"))
        level = self._get_level(scope.get("level_id"))
        bname = building.name if building else None
        lname = level.name if level else None
        count = len(enriched_targets)
        batch_label = None
        if bname and lname:
            batch_label = f"{bname} - {lname} ({count})"
        elif bname:
            batch_label = f"{bname} ({count})"
        elif lname:
            batch_label = f"{lname} ({count})"

        meta = dict(raw.get("meta") or {})
        if batch_label:
            meta["batch"] = batch_label

        # Return enriched mapping
        return {
            "scope": {
                "building_id": scope.get("building_id"),
                "level_id": scope.get("level_id"),
                "zone_id": scope.get("zone_id"),
                "subzone_id": scope.get("subzone_id"),
            },
            "targets": enriched_targets,
            "meta": meta,
        }


class ScheduleDetailSerializer(serializers.ModelSerializer):
    purpose_name = serializers.SerializerMethodField()
    phase_name   = serializers.CharField(source="phase.name", read_only=True)
    stage_name   = serializers.CharField(source="stage.name", read_only=True)
    assignees    = ScheduleAssigneeSerializer(many=True, read_only=True)
    mappings     = ScheduleMappingSerializer(many=True, read_only=True)

    class Meta:
        model  = Schedule
        fields = [
            "id", "project", "purpose", "purpose_name", "phase", "phase_name",
            "stage", "stage_name", "start_date", "end_date", "remind_before_days",
            "status", "rejected_by_id",
            "is_active", "created_by", "created_at", "updated_at",
            "assignees", "mappings",
        ]

    def get_purpose_name(self, obj):
        cp = getattr(obj.purpose, "name", None)   # ClientPurpose
        ap = getattr(cp, "purpose", None)         # AllPurpose
        return getattr(ap, "name", str(obj.purpose_id))




class AllPurposeSerializer(serializers.ModelSerializer):
    class Meta:
        model = AllPurpose
        fields = ['id', 'name', 'created_by', 'created_at']
        read_only_fields = ['created_by', 'created_at']


class ClientPurposeSerializer(serializers.ModelSerializer):
    purpose = AllPurposeSerializer(read_only=True)
    purpose_id = serializers.PrimaryKeyRelatedField(queryset=AllPurpose.objects.all(), source='purpose', write_only=True)
    class Meta:
        model = ClientPurpose
        fields = ['id', 'client_id', 'purpose', 'purpose_id' , 'assigned_by', 'assigned_at']
        read_only_fields = ['assigned_by', 'assigned_at']

class ZoneSerializer(serializers.ModelSerializer):
    class Meta:
        model = Zone
        fields = ['id', 'name']

class BuildingSerializer(serializers.ModelSerializer):
    zones = ZoneSerializer(many=True, source='zone_set', read_only=True)

    class Meta:
        model = Building
        fields = ['id', 'name','project', 'zones']

class BuildingLightweightSerializer(serializers.ModelSerializer):
    building_id = serializers.IntegerField(
        source='id',
        read_only=True
    )

    building_name = serializers.CharField(
        source='name',
        read_only=True
    )

    class Meta:
        model = Building
        fields = [
            'building_id',
            'building_name'
        ]

class ProjectSerializer(serializers.ModelSerializer):
    buildings = BuildingSerializer(many=True, source="building_set", read_only=True)

    class Meta:
        model = Project
        fields = '__all__'

    def validate(self, data):
        token = self.context.get('auth_token')
        headers = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"

        if self.instance:
            org_id = data.get('organization_id', getattr(self.instance, 'organization_id', None))
            comp_id = data.get('company_id', getattr(self.instance, 'company_id', None))
            ent_id = data.get('entity_id', getattr(self.instance, 'entity_id', None))
            created_by = data.get('created_by', getattr(self.instance, 'created_by', None))
        else:
            org_id = data.get('organization_id')
            comp_id = data.get('company_id')
            ent_id = data.get('entity_id')
            created_by = data.get('created_by')

        # Exactly one of org/company/entity must be set
        ids = [bool(org_id), bool(comp_id), bool(ent_id)]
        if sum(ids) < 1:
            raise serializers.ValidationError("Atleast one of organization_id, company_id, or entity_id must be set.")

        # Only validate against external services if the field was actually provided in the request
        if 'organization_id' in data and org_id:
            url = f"{ORGANIZATION_SERVICE_URL}{org_id}/"
            resp = requests.get(url, headers=headers)
            if resp.status_code != 200:
                raise serializers.ValidationError({"organization_id": "Organization does not exist."})

        if 'company_id' in data and comp_id:
            url = f"{COMPANY_SERVICE_URL}{comp_id}/"
            resp = requests.get(url, headers=headers)
            if resp.status_code != 200:
                raise serializers.ValidationError({"company_id": "Company does not exist."})

        if 'entity_id' in data and ent_id:
            url = f"{ENTITY_SERVICE_URL}{ent_id}/"
            resp = requests.get(url, headers=headers)
            if resp.status_code != 200:
                raise serializers.ValidationError({"entity_id": "Entity does not exist."})

        if 'created_by' in data and created_by:
            url = f"{USER_SERVICE_URL}{created_by}/"
            resp = requests.get(url, headers=headers)
            if resp.status_code != 200:
                raise serializers.ValidationError({"created_by": "User does not exist."})
        return data

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if instance.image and "image" in data and data["image"]:
            request = self.context.get("request")
            img_url = instance.image.url
            if request:
                # Ensure /projects prefix is preserved for Nginx reverse-proxy
                if img_url.startswith('/media/'):
                    img_url = '/projects' + img_url
                data["image"] = request.build_absolute_uri(img_url)
            else:
                if img_url.startswith('/media/'):
                    data["image"] = 'https://konstruct.world/projects' + img_url
                elif not img_url.startswith(('http://', 'https://')):
                    data["image"] = f'https://konstruct.world/projects/media/{img_url.lstrip("/")}'
                else:
                    data["image"] = img_url
        return data


import decimal

class CoordinateDecimalField(serializers.DecimalField):
    """
    Decimal field for geographic coordinates (latitude, longitude).
    Automatically quantizes/rounds float or high-precision string inputs
    to the configured decimal_places (default 16) to prevent DRF max_digits validation errors.
    """
    def to_internal_value(self, data):
        if data is None or data == "":
            return None
        try:
            d = decimal.Decimal(str(data).strip())
            if not d.is_nan() and d not in (decimal.Decimal("Inf"), decimal.Decimal("-Inf")):
                if self.decimal_places is not None:
                    target_exp = decimal.Decimal("10") ** -self.decimal_places
                    d = d.quantize(target_exp, rounding=decimal.ROUND_HALF_UP)
                data = str(d)
        except Exception:
            pass
        return super().to_internal_value(data)


class SiteGeoFenceSerializer(serializers.ModelSerializer):
    latitude = CoordinateDecimalField(max_digits=22, decimal_places=16, required=False, allow_null=True)
    longitude = CoordinateDecimalField(max_digits=22, decimal_places=16, required=False, allow_null=True)
    is_geofence_configured = serializers.BooleanField(read_only=True)
    status = serializers.SerializerMethodField()

    class Meta:
        model = Project
        fields = [
            'id',
            'name',
            'latitude',
            'longitude',
            'geofence_radius',
            'geofence_enabled',
            'updated_by',
            'updated_at',
            'is_geofence_configured',
            'status',
        ]

    def get_status(self, obj):
        if not obj.geofence_enabled:
            return "GEOFENCE_DISABLED"
        if not obj.is_geofence_configured:
            return "LOCATION_NOT_CONFIGURED"
        return "GEOFENCE_ENABLED"

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not instance.geofence_enabled:
            data['latitude'] = None
            data['longitude'] = None
            data['is_geofence_configured'] = False
            data['status'] = "GEOFENCE_DISABLED"
        return data


class SiteGeoFenceUpdateSerializer(serializers.Serializer):
    latitude = CoordinateDecimalField(max_digits=22, decimal_places=16, required=False, allow_null=True)
    longitude = CoordinateDecimalField(max_digits=22, decimal_places=16, required=False, allow_null=True)
    geofence_radius = serializers.IntegerField(default=100, required=False)
    geofence_enabled = serializers.BooleanField(default=True, required=False)

    def validate_latitude(self, value):
        if value is not None:
            f_val = float(value)
            if not (-90.0 <= f_val <= 90.0):
                raise serializers.ValidationError("Latitude must be between -90 and 90 degrees.")
        return value

    def validate_longitude(self, value):
        if value is not None:
            f_val = float(value)
            if not (-180.0 <= f_val <= 180.0):
                raise serializers.ValidationError("Longitude must be between -180 and 180 degrees.")
        return value

    def validate_geofence_radius(self, value):
        if value is not None:
            if value <= 0:
                raise serializers.ValidationError("Geofence radius must be a positive number greater than 0.")
            if value > 5000:
                raise serializers.ValidationError("Geofence radius cannot exceed 5000 meters.")
        return value


# class PurposeSerializer(serializers.ModelSerializer):
#     name = ClientPurposeSerializer(read_only=True)
#     name_id = serializers.PrimaryKeyRelatedField(
#         queryset=ClientPurpose.objects.all(),
#         source='name',
#         write_only=True
#     )

#     class Meta:
#         model = Purpose
#         fields = ['id', 'project', 'name', 'name_id', 'is_active']

import sys

def safe_debug_print(request, *args, **kwargs):
    # Only print if there's a request (normal HTTP request) and not running manage.py commands
    if request is not None and not (len(sys.argv) > 1 and sys.argv[0].endswith('manage.py')):
        print(*args, **kwargs)

# serializers.py

class ProjectNameIdSerializer(serializers.ModelSerializer):
    class Meta:
        model = Project
        fields = ["id", "name"]

class PurposeSerializer(serializers.ModelSerializer):
    name = ClientPurposeSerializer(read_only=True)
    name_id = serializers.PrimaryKeyRelatedField(
        queryset=ClientPurpose.objects.none(),  # Will be filtered per request
        source='name',
        write_only=True
    )

    class Meta:
        model = Purpose
        fields = ['id', 'project', 'name', 'name_id', 'is_active','is_current']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')

        safe_debug_print(request, f"🔍 SERIALIZER DEBUG - Request exists: {request is not None}")

        if request:
            safe_debug_print(request, f"🔍 SERIALIZER DEBUG - Request method: {request.method}")
            safe_debug_print(request, f"🔍 SERIALIZER DEBUG - Request path: {request.path}")
            safe_debug_print(request, f"🔍 SERIALIZER DEBUG - Request user: {request.user}")
            safe_debug_print(request, f"🔍 SERIALIZER DEBUG - User is authenticated: {request.user.is_authenticated}")

            if hasattr(request, 'user') and request.user.is_authenticated:
                # Try multiple ways to get client_id
                user_client_id = None

                # Method 1: Direct client_id field
                if hasattr(request.user, 'client_id'):
                    user_client_id = request.user.client_id
                    safe_debug_print(request, f"🔍 SERIALIZER DEBUG - Found client_id in user: {user_client_id}")

                # Method 2: Use user.id as client_id (common pattern)
                if not user_client_id:
                    user_client_id = request.user.id
                    safe_debug_print(request, f"🔍 SERIALIZER DEBUG - Using user.id as client_id: {user_client_id}")

                # Method 3: Try to get from URL parameters
                if not user_client_id and hasattr(request, 'resolver_match'):
                    url_kwargs = getattr(request.resolver_match, 'kwargs', {})
                    user_client_id = url_kwargs.get('client_id') or url_kwargs.get('user_id')
                    safe_debug_print(request, f"🔍 SERIALIZER DEBUG - Found in URL kwargs: {user_client_id}")

                safe_debug_print(request, f"🔍 SERIALIZER DEBUG - Final user_client_id: {user_client_id}")

                if user_client_id:
                    # Filter ClientPurposes by this client_id
                    queryset = ClientPurpose.objects.filter(client_id=user_client_id)
                    all_client_purposes = list(queryset.values('id', 'client_id', 'purpose__name'))
                    safe_debug_print(request, f"🔍 SERIALIZER DEBUG - Available ClientPurposes: {all_client_purposes}")
                    safe_debug_print(request, f"🔍 SERIALIZER DEBUG - ClientPurpose count: {queryset.count()}")
                    # Check if ClientPurpose ID 10 exists in this queryset
                    cp_10_exists = queryset.filter(id=10).exists()
                    safe_debug_print(request, f"🔍 SERIALIZER DEBUG - ClientPurpose ID 10 exists: {cp_10_exists}")

                    self.fields['name_id'].queryset = queryset
                else:
                    safe_debug_print(request, f"🔍 SERIALIZER DEBUG - No client_id found, using empty queryset")
                    self.fields['name_id'].queryset = ClientPurpose.objects.none()
            else:
                safe_debug_print(request, f"🔍 SERIALIZER DEBUG - User not authenticated or no user")
                self.fields['name_id'].queryset = ClientPurpose.objects.none()
        else:
            safe_debug_print(request, f"🔍 SERIALIZER DEBUG - No request found")
            self.fields['name_id'].queryset = ClientPurpose.objects.none()

        # Final queryset check
        final_queryset = self.fields['name_id'].queryset
        safe_debug_print(request, f"🔍 SERIALIZER DEBUG - Final queryset count: {final_queryset.count()}")
        safe_debug_print(request, f"🔍 SERIALIZER DEBUG - Final queryset IDs: {list(final_queryset.values_list('id', flat=True))}")

class PhaseSerializer(serializers.ModelSerializer):
    purpose = PurposeSerializer(read_only=True)
    purpose_id = serializers.PrimaryKeyRelatedField(
        queryset=Purpose.objects.all(),
        source='purpose',
        write_only=True
    )

    class Meta:
        model = Phase
        fields = ['id', 'project', 'purpose', 'purpose_id', 'name', 'is_active','sequence']

from rest_framework import serializers

class PhasePurposeLightweightSerializer(serializers.ModelSerializer):
    phase_id = serializers.IntegerField(
        source='id',
        read_only=True
    )

    purpose_id = serializers.IntegerField(
        source='purpose.name.purpose.id',
        read_only=True
    )

    purpose_name = serializers.CharField(
        source='purpose.name.purpose.name',
        read_only=True
    )

    phase_name = serializers.CharField(
        source='name',
        read_only=True
    )

    class Meta:
        model = Phase
        fields = [
            'phase_id',
            'phase_name',
            'purpose_id',
            'purpose_name'
        ]

class StageSerializer(serializers.ModelSerializer):
    purpose = PurposeSerializer(read_only=True)
    purpose_id = serializers.PrimaryKeyRelatedField(
        queryset=Purpose.objects.all(),
        source='purpose',
        write_only=True
    )

    class Meta:
        model = Stage
        fields = ['id','project','purpose', 'purpose_id', 'phase', 'name', 'sequence', 'is_active']

class StagePhaseLightweightSerializer(serializers.ModelSerializer):
    stage_id = serializers.IntegerField(
        source='id',
        read_only=True
    )

    stage_name = serializers.CharField(
        source='name',
        read_only=True
    )

    phase_id = serializers.IntegerField(
        source='phase.id',
        read_only=True
    )

    phase_name = serializers.CharField(
        source='phase.name',
        read_only=True
    )

    class Meta:
        model = Stage
        fields = [
            'phase_id',
            'phase_name',
            'stage_id',
            'stage_name'
        ]


class SubzoneSerializer(serializers.ModelSerializer):
    class Meta:
        model = Subzone
        fields = ['id', 'zone', 'name']


class LevelSerializer(serializers.ModelSerializer):
    class Meta:
        model = Level
        fields = ['id', 'name', 'building']




class FlattypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Flattype
        fields = ['id', 'project', 'rooms', 'type_name']


class FlatSerializer(serializers.ModelSerializer):
    class Meta:
        model = Flat
        fields = ['id', 'project', 'building', 'level', 'flattype', 'number']

class FlatLightweightSerializer(serializers.ModelSerializer):
    flat_id = serializers.IntegerField(
        source='id',
        read_only=True
    )

    flat_number = serializers.CharField(
        source='number',
        read_only=True
    )

    flat_type_id = serializers.IntegerField(
        source='flattype.id',
        read_only=True
    )

    flat_type_name = serializers.CharField(
        source='flattype.type_name',
        read_only=True
    )

    class Meta:
        model = Flat
        fields = [
            'flat_id',
            'flat_number',
            'flat_type_id',
            'flat_type_name'
        ]

class FlatTypeMiniSerializer(serializers.ModelSerializer):
    class Meta:
        model = Flattype
        fields = ['id', 'type_name']

class FlatMiniSerializer(serializers.ModelSerializer):
    flattype = FlatTypeMiniSerializer(read_only=True)

    class Meta:
        model = Flat
        fields = ['id', 'number', 'flattype']

class LevelWithFlatsSerializer(serializers.ModelSerializer):
    flats = serializers.SerializerMethodField()

    class Meta:
        model = Level
        fields = ['id', 'name', 'flats']

    def get_flats(self, obj):
        flats = obj.flat_set.select_related('flattype').all()
        return FlatMiniSerializer(flats, many=True).data





class PhaseListByProject(APIView):
    def get(self, request, project_id):
        try:
            phases = Phase.objects.filter(project_id=project_id)
            serializer = PhaseSerializer(phases, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Project.DoesNotExist:
            return Response({"detail": "Project not found."}, status=status.HTTP_404_NOT_FOUND)

class BuildingWithLevelsSerializer(serializers.ModelSerializer):
    levels = LevelSerializer(many=True, source='level_set', read_only=True)

    class Meta:
        model = Building
        fields = ['id', 'name', 'levels']


class ZoneWithSubzonesSerializer(serializers.ModelSerializer):
    subzones = SubzoneSerializer(many=True, read_only=True)
    class Meta:
        model = Zone
        fields = ['id', 'building', 'level', 'name', 'subzones']


class LevelWithZonesSerializer(serializers.ModelSerializer):
    zones = ZoneWithSubzonesSerializer(many=True, source='zone_set', read_only=True)
    class Meta:
        model = Level
        fields = ['id', 'name', 'zones']

class BuildingWithLevelsAndZonesSerializer(serializers.ModelSerializer):
    levels = LevelWithZonesSerializer(many=True, source='level_set', read_only=True)
    class Meta:
        model = Building
        fields = ['id', 'name', 'levels']


class BuildingWithLevelsZonesCreateSerializer(serializers.ModelSerializer):
    levels = LevelSerializer(many=True, required=False)

    class Meta:
        model = Building
        fields = ['id', 'name', 'project', 'levels']

    def create(self, validated_data):
        levels_data = validated_data.pop('levels', [])
        building = Building.objects.create(**validated_data)
        for level_data in levels_data:
            zones_data = level_data.pop('zones', [])
            level = Level.objects.create(building=building, **level_data)
            for zone_data in zones_data:
                subzones_data = zone_data.pop('subzones', [])
                zone = Zone.objects.create(building=building, level=level, **zone_data)
                for subzone_data in subzones_data:
                    Subzone.objects.create(zone=zone, **subzone_data)
        return building


class SubzoneCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Subzone
        fields = ["name"]

class ZoneCreateSerializer(serializers.ModelSerializer):
    subzones = SubzoneCreateSerializer(many=True, required=False)

    class Meta:
        model = Zone
        fields = ["name", "subzones"]

class LevelZoneBulkCreateSerializer(serializers.Serializer):
    level = serializers.PrimaryKeyRelatedField(queryset=Level.objects.all())
    zones = ZoneCreateSerializer(many=True)

    def create(self, validated_data):
        level = validated_data["level"]
        zones_data = validated_data.get("zones", [])
        created_zones = []
        for zone_data in zones_data:
            subzones_data = zone_data.pop("subzones", [])
            zone = Zone.objects.create(
                name=zone_data["name"],
                building=level.building,
                level=level,
            )
            for subzone_data in subzones_data:
                Subzone.objects.create(
                    name=subzone_data["name"],
                    zone=zone,
                )
            created_zones.append(zone)
        return {"level": level, "zones": created_zones}



class RoomSerializer(serializers.ModelSerializer):
    class Meta:
        model = Rooms
        fields = '__all__'


class CategorySimpleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ['id', 'name','project']

class CategoryLevel1SimpleSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategoryLevel1
        fields = ['id', 'name', 'category', 'created_by']

class CategoryLevel2SimpleSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategoryLevel2
        fields = ['id', 'name', 'category_level1', 'created_by']

class CategoryLevel3SimpleSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategoryLevel3
        fields = ['id', 'name', 'category_level2', 'created_by']

class CategoryLevel4SimpleSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategoryLevel4
        fields = ['id', 'name', 'category_level3', 'created_by']

class CategoryLevel5SimpleSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategoryLevel5
        fields = ['id', 'name', 'category_level4', 'created_by']

class CategoryLevel6SimpleSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategoryLevel6
        fields = ['id', 'name', 'category_level5', 'created_by']



class CategoryLevel6Serializer(serializers.ModelSerializer):
    class Meta:
        model = CategoryLevel6
        fields = ['id', 'name','category_level5','created_by']

class CategoryLevel5Serializer(serializers.ModelSerializer):
    level6 = CategoryLevel6Serializer(many=True, read_only=True)

    class Meta:
        model = CategoryLevel5
        fields = ['id', 'name', 'level6']

class CategoryLevel4Serializer(serializers.ModelSerializer):
    level5 = CategoryLevel5Serializer(many=True, read_only=True)

    class Meta:
        model = CategoryLevel4
        fields = ['id', 'name', 'level5']

class CategoryLevel3Serializer(serializers.ModelSerializer):
    level4 = CategoryLevel4Serializer(many=True, read_only=True)

    class Meta:
        model = CategoryLevel3
        fields = ['id', 'name', 'level4']

class CategoryLevel2Serializer(serializers.ModelSerializer):
    level3 = CategoryLevel3Serializer(many=True, read_only=True)

    class Meta:
        model = CategoryLevel2
        fields = ['id', 'name', 'level3']

class CategoryLevel1Serializer(serializers.ModelSerializer):
    level2 = CategoryLevel2Serializer(many=True, read_only=True)

    class Meta:
        model = CategoryLevel1
        fields = ['id', 'name', 'level2']

class CategorySerializer(serializers.ModelSerializer):
    level1 = CategoryLevel1Serializer(many=True, read_only=True)

    class Meta:
        model = Category
        fields = ['id', 'name', 'level1']




class ZoneWithFlatsSerializer(serializers.ModelSerializer):
    flats = serializers.SerializerMethodField()

    class Meta:
        model = Zone
        fields = ['id', 'name', 'level', 'building', 'flats']

    def get_flats(self, obj):
        # You may need to adjust this if you have a direct relation, otherwise filter by level/building/zone
        flats = Flat.objects.filter(level=obj.level, building=obj.building)
        return FlatSerializer(flats, many=True).data

class LevelWithZonesAndFlatsSerializer(serializers.ModelSerializer):
    zones = ZoneWithFlatsSerializer(many=True, source='zone_set', read_only=True)

    class Meta:
        model = Level
        fields = ['id', 'name', 'zones']

class BuildingWithAllDetailsSerializer(serializers.ModelSerializer):
    levels = LevelWithZonesAndFlatsSerializer(many=True, source='level_set', read_only=True)

    class Meta:
        model = Building
        fields = ['id', 'name', 'levels']




class TransferRuleSerializer(serializers.ModelSerializer):
    true_level = serializers.SerializerMethodField()

    class Meta:
        model = TransferRule
        fields = [
            'id', 'project', 'flat_level', 'room_level',
            'checklist_level', 'question_level', 'Zone_level',
            'true_level'   # Include the new field
        ]

    def get_true_level(self, obj):
        for field in ['flat_level', 'room_level', 'checklist_level', 'question_level', 'Zone_level']:
            if getattr(obj, field):
                return field
        return None


#class ProjectSerializer(serializers.ModelSerializer):
#    buildings = BuildingSerializer(many=True, source='building_set', read_only=True)
#    class Meta:
#        model = Project
#        fields = [
#            'id', 'name', 'organization_id', 'company_id', 'entity_id', 'image', 'created_by','buildings','skip_supervisory','checklist_repoetory',
#'maker_to_chechker',
#        ]


class CategoryLevel6TreeSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategoryLevel6
        fields = ['id', 'name']

class CategoryLevel5TreeSerializer(serializers.ModelSerializer):
    level6 = CategoryLevel6TreeSerializer(many=True, read_only=True)
    class Meta:
        model = CategoryLevel5
        fields = ['id', 'name', 'level6']

class CategoryLevel4TreeSerializer(serializers.ModelSerializer):
    level5 = CategoryLevel5TreeSerializer(many=True, read_only=True)
    class Meta:
        model = CategoryLevel4
        fields = ['id', 'name', 'level5']

class CategoryLevel3TreeSerializer(serializers.ModelSerializer):
    level4 = CategoryLevel4TreeSerializer(many=True, read_only=True)
    class Meta:
        model = CategoryLevel3
        fields = ['id', 'name', 'level4']

class CategoryLevel2TreeSerializer(serializers.ModelSerializer):
    level3 = CategoryLevel3TreeSerializer(many=True,  read_only=True)
    class Meta:
        model = CategoryLevel2
        fields = ['id', 'name', 'level3']

class CategoryLevel1TreeSerializer(serializers.ModelSerializer):
    level2 = CategoryLevel2TreeSerializer(many=True, read_only=True)
    class Meta:
        model = CategoryLevel1
        fields = ['id', 'name', 'level2']

class CategoryTreeSerializer(serializers.ModelSerializer):
    level1 = CategoryLevel1TreeSerializer(many=True,  read_only=True)
    class Meta:
        model = Category
        fields = ['id', 'name', 'level1']



class FlattypeSerializerWithrooms(serializers.ModelSerializer):
    rooms = RoomSerializer(many=True, read_only=True)
    class Meta:
        model = Flattype
        fields = ['id', 'type_name', 'rooms']


class SubzoneWithFlatsSerializer(serializers.ModelSerializer):
    flats = serializers.SerializerMethodField()
    class Meta:
        model = Subzone
        fields = ['id', 'name', 'flats']
    def get_flats(self, obj):
        flats = Flat.objects.filter(subzone=obj)
        return FlatMiniSerializer(flats, many=True).data

# -- Zone: Subzones OR direct flats if no subzone --
class ZoneWithSubzonesAndFlatsSerializer(serializers.ModelSerializer):
    subzones = serializers.SerializerMethodField()
    flats = serializers.SerializerMethodField()
    class Meta:
        model = Zone
        fields = ['id', 'name', 'subzones', 'flats']
    def get_subzones(self, obj):
        subzones = obj.subzones.all()
        # Only include subzones with at least one flat
        subzones = [sz for sz in subzones if Flat.objects.filter(subzone=sz).exists()]
        return SubzoneWithFlatsSerializer(subzones, many=True).data
    def get_flats(self, obj):
        # Flats directly assigned to this zone but not to any subzone
        flats = Flat.objects.filter(zone=obj, subzone__isnull=True)
        return FlatMiniSerializer(flats, many=True).data

# -- Level: Zones or direct flats if no zone --
class LevelNestedSerializer(serializers.ModelSerializer):
    zones = serializers.SerializerMethodField()
    flats = serializers.SerializerMethodField()

    class Meta:
        model = Level
        fields = ['id', 'name', 'zones', 'flats']

    def get_zones(self, obj):
        """
        Har level ke saare zones dikhao, chahe unke andar flats ho ya na ho.
        Tumne bola: 'level ke hisab se zones hote hai' → yahi behavior chahiye.
        """
        zones = Zone.objects.filter(level=obj).order_by("id")
        return ZoneWithSubzonesAndFlatsSerializer(zones, many=True).data

    def get_flats(self, obj):
        # Flats not assigned to any zone or subzone for this level
        flats = Flat.objects.filter(level=obj, zone__isnull=True, subzone__isnull=True)
        return FlatMiniSerializer(flats, many=True).data

# -- Building with custom Levels --
class BuildingWithCustomLevelsSerializer(serializers.ModelSerializer):
    levels = LevelNestedSerializer(many=True, source='level_set', read_only=True)
    class Meta:
        model = Building
        fields = ['id', 'name', 'levels']

# -- Project with buildings --
class ProjectDeepCustomSerializer(serializers.ModelSerializer):
    buildings = BuildingWithCustomLevelsSerializer(many=True, source='building_set', read_only=True)
    class Meta:
        model = Project
        fields = ['id', 'name', 'organization_id', 'company_id', 'entity_id', 'image', 'created_by', 'buildings']
