
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework import status,generics
from rest_framework import viewsets, permissions
from rest_framework.permissions import IsAuthenticated

from .models import (
    Project, Purpose, Phase, Stage, Building, Level,
    Zone, Flattype, Flat,Subzone,Rooms,    Category, CategoryLevel1, CategoryLevel2, CategoryLevel3,
    CategoryLevel4, CategoryLevel5, CategoryLevel6,TransferRule
)
from .serializers import CategoryTreeSerializer
from .models import AllPurpose, ClientPurpose
from .serializers import AllPurposeSerializer, ClientPurposeSerializer
import requests
from .serializers import (
    ProjectSerializer, PurposeSerializer, PhaseSerializer,
    StageSerializer, BuildingSerializer, LevelSerializer,
    ZoneSerializer, FlattypeSerializer, FlatSerializer,BuildingWithLevelsSerializer,
    BuildingWithLevelsAndZonesSerializer,SubzoneSerializer,BuildingWithLevelsZonesCreateSerializer,
    LevelZoneBulkCreateSerializer,RoomSerializer,
    CategorySerializer, CategoryLevel1Serializer, CategoryLevel2Serializer, CategoryLevel3Serializer,
    CategoryLevel4Serializer, CategoryLevel5Serializer, CategoryLevel6Serializer
    ,BuildingWithAllDetailsSerializer,TransferRuleSerializer,CategorySimpleSerializer,
       CategoryLevel1SimpleSerializer, CategoryLevel2SimpleSerializer,
    CategoryLevel3SimpleSerializer, CategoryLevel4SimpleSerializer,
    CategoryLevel5SimpleSerializer, CategoryLevel6SimpleSerializer,
PhasePurposeLightweightSerializer, StagePhaseLightweightSerializer,
BuildingLightweightSerializer,
FlatLightweightSerializer,
ProjectNameIdSerializer,
SiteGeoFenceSerializer,
SiteGeoFenceUpdateSerializer,
)
from .geo_fence_service import (
    validate_site_location,
    calculate_haversine_distance,
    validate_coordinates,
)
# Base URLs for internal microservice calls
USER_SERVICE_INTERNAL_BASE = "https://konstruct.world/users"
CHECKLIST_SERVICE_INTERNAL_BASE = "https://konstruct.world/checklists"
ORG_SERVICE_INTERNAL_BASE = "https://konstruct.world/organizations"


USER_SERVICE_URL = "https://konstruct.world/users/"  # To fetch users if needed

# projects/views.py
from collections import defaultdict
import requests

from django.db import transaction
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status, permissions

from .models import (
    Project, Purpose, Phase, Stage,
    Building, Level, Zone, Subzone, Flat,
    Schedule, SchedulePerson, ScheduleMapping
)
from .serializers import (
    ScheduleBulkCreateSerializer,
    ScheduleDetailSerializer,
)

USERS_BY_PROJECT_URL = "https://konstruct.world/users/v2/users/by-project/"


# ---------------------------
# Helper builders
# ---------------------------
def build_purpose_phase_stage_tree(project_id: int):
    phases_qs = (
        Phase.objects.filter(project_id=project_id, is_active=True)
        .prefetch_related(
            Prefetch("stages", queryset=Stage.objects.filter(is_active=True).order_by("sequence", "id"))
        )
        .order_by("sequence", "id")
    )

    purposes = (
        Purpose.objects
        .filter(project_id=project_id, is_active=True)
        .select_related("name__purpose")   # Purpose.name -> ClientPurpose -> AllPurpose
        .prefetch_related(Prefetch("phases", queryset=phases_qs))
        .order_by("id")
    )

    out = []
    for p in purposes:
        label = getattr(getattr(p.name, "purpose", None), "name", str(p.name_id))
        p_item = {
            "id": p.id,
            "label": label,
            "is_current": p.is_current,
            "phases": []
        }
        for ph in p.phases.all():
            p_item["phases"].append({
                "id": ph.id,
                "name": ph.name,
                "sequence": ph.sequence,
                "stages": [
                    {"id": st.id, "name": st.name, "sequence": st.sequence}
                    for st in ph.stages.all()
                ]
            })
        out.append(p_item)
    return out


def build_structure_tree(project_id: int):
    """
    buildings -> levels -> zones -> subzones -> flats
    Flats are placed under the deepest container they belong to.
    """
    buildings = list(Building.objects.filter(project_id=project_id).order_by("id"))
    levels    = list(Level.objects.filter(building__project_id=project_id).order_by("id"))
    zones     = list(Zone.objects.filter(building__project_id=project_id).order_by("id"))
    subzones  = list(Subzone.objects.filter(zone__building__project_id=project_id).order_by("id"))
    flats     = list(Flat.objects.filter(project_id=project_id).order_by("id"))

    levels_by_building = defaultdict(list)
    for lv in levels:
        levels_by_building[lv.building_id].append(lv)

    zones_by_level = defaultdict(list)
    for z in zones:
        zones_by_level[z.level_id].append(z)

    subzones_by_zone = defaultdict(list)
    for sz in subzones:
        subzones_by_zone[sz.zone_id].append(sz)

    flats_by_subzone = defaultdict(list)
    flats_by_zone_no_sub = defaultdict(list)
    flats_level_orphans = defaultdict(list)  # level_id -> flats without zone

    for f in flats:
        f_item = {"id": f.id, "number": f.number, "status": f.status, "flattype_id": f.flattype_id}
        if f.subzone_id:
            flats_by_subzone[f.subzone_id].append(f_item)
        elif f.zone_id:
            flats_by_zone_no_sub[f.zone_id].append(f_item)
        else:
            flats_level_orphans[f.level_id].append(f_item)

    out_buildings = []
    for b in buildings:
        b_item = {"id": b.id, "name": b.name, "levels": []}
        for lv in levels_by_building.get(b.id, []):
            lv_item = {
                "id": lv.id,
                "name": lv.name,
                "zones": [],
                "level_orphan_flats": flats_level_orphans.get(lv.id, []),
            }
            for z in zones_by_level.get(lv.id, []):
                z_item = {
                    "id": z.id,
                    "name": z.name,
                    "subzones": [],
                    "flats": flats_by_zone_no_sub.get(z.id, []),
                }
                for sz in subzones_by_zone.get(z.id, []):
                    z_item["subzones"].append({
                        "id": sz.id,
                        "name": sz.name,
                        "flats": flats_by_subzone.get(sz.id, []),
                    })
                lv_item["zones"].append(z_item)
            b_item["levels"].append(lv_item)
        out_buildings.append(b_item)

    return {"buildings": out_buildings}


def fetch_users_for_project(request, project_id: int):
    """
    Calls users service; passes Authorization header through.
    Accepts either {"users":[...]} or a plain list.
    """
    headers = {}
    auth = request.META.get("HTTP_AUTHORIZATION")
    if auth:
        headers["Authorization"] = auth
    try:
        r = requests.get(
            USERS_BY_PROJECT_URL,
            params={"project_id": project_id},
            headers=headers,
            timeout=8,
        )
        r.raise_for_status()
        data = r.json()
        return data.get("users") if isinstance(data, dict) else data
    except Exception as e:
        return {"error": str(e), "users": []}


USERS_BY_PROJECT_URL = "https://konstruct.world/users/v2/users/by-project/"


# ---------------------------
# Helper builders
# ---------------------------
def build_purpose_phase_stage_tree(project_id: int):
    """
    Build purposes -> phases -> stages tree for a project.
    """
    phases_qs = (
        Phase.objects.filter(project_id=project_id, is_active=True)
        .prefetch_related(
            Prefetch(
                "stages",
                queryset=Stage.objects.filter(is_active=True).order_by("sequence", "id")
            )
        )
        .order_by("sequence", "id")
    )

    purposes = (
        Purpose.objects
        .filter(project_id=project_id, is_active=True)
        .select_related("name__purpose")  # ClientPurpose -> AllPurpose
        .prefetch_related(Prefetch("phases", queryset=phases_qs))
        .order_by("id")
    )

    out = []
    for p in purposes:
        # Purpose.name -> ClientPurpose; .purpose -> AllPurpose
        label = getattr(getattr(p.name, "purpose", None), "name", str(p.name_id))
        p_item = {
            "id": p.id,
            "label": label,
            "is_current": p.is_current,
            "phases": []
        }
        for ph in p.phases.all():
            p_item["phases"].append({
                "id": ph.id,
                "name": ph.name,
                "sequence": ph.sequence,
                "stages": [
                    {"id": st.id, "name": st.name, "sequence": st.sequence}
                    for st in ph.stages.all()
                ],
            })
        out.append(p_item)
    return out


def build_structure_tree(project_id: int):
    """
    buildings -> levels -> zones -> subzones -> flats
    Flats are placed under the deepest container they belong to.
    """
    buildings = list(Building.objects.filter(project_id=project_id).order_by("id"))
    levels    = list(Level.objects.filter(building__project_id=project_id).order_by("id"))
    zones     = list(Zone.objects.filter(building__project_id=project_id).order_by("id"))
    subzones  = list(Subzone.objects.filter(zone__building__project_id=project_id).order_by("id"))
    flats     = list(Flat.objects.filter(project_id=project_id).order_by("id"))

    levels_by_building = defaultdict(list)
    for lv in levels:
        levels_by_building[lv.building_id].append(lv)

    zones_by_level = defaultdict(list)
    for z in zones:
        zones_by_level[z.level_id].append(z)

    subzones_by_zone = defaultdict(list)
    for sz in subzones:
        subzones_by_zone[sz.zone_id].append(sz)

    flats_by_subzone = defaultdict(list)
    flats_by_zone_no_sub = defaultdict(list)
    flats_level_orphans = defaultdict(list)  # level_id -> flats without zone

    for f in flats:
        f_item = {"id": f.id, "number": f.number, "status": f.status, "flattype_id": f.flattype_id}
        if f.subzone_id:
            flats_by_subzone[f.subzone_id].append(f_item)
        elif f.zone_id:
            flats_by_zone_no_sub[f.zone_id].append(f_item)
        else:
            flats_level_orphans[f.level_id].append(f_item)

    out_buildings = []
    for b in buildings:
        b_item = {"id": b.id, "name": b.name, "levels": []}
        for lv in levels_by_building.get(b.id, []):
            lv_item = {
                "id": lv.id,
                "name": lv.name,
                "zones": [],
                "level_orphan_flats": flats_level_orphans.get(lv.id, []),
            }
            for z in zones_by_level.get(lv.id, []):
                z_item = {
                    "id": z.id,
                    "name": z.name,
                    "subzones": [],
                    "flats": flats_by_zone_no_sub.get(z.id, []),
                }
                for sz in subzones_by_zone.get(z.id, []):
                    z_item["subzones"].append({
                        "id": sz.id,
                        "name": sz.name,
                        "flats": flats_by_subzone.get(sz.id, []),
                    })
                lv_item["zones"].append(z_item)
            b_item["levels"].append(lv_item)
        out_buildings.append(b_item)

    return {"buildings": out_buildings}


def fetch_users_for_project(request, project_id: int):
    """
    Calls users service; passes Authorization header through.
    Accepts either {"users":[...]} or a plain list.
    """
    headers = {}
    auth = request.META.get("HTTP_AUTHORIZATION")
    if auth:
        headers["Authorization"] = auth
    try:
        r = requests.get(
            USERS_BY_PROJECT_URL,
            params={"project_id": project_id},
            headers=headers,
            timeout=8,
        )
        r.raise_for_status()
        data = r.json()
        return data.get("users") if isinstance(data, dict) else data
    except Exception as e:
        return {"error": str(e), "users": []}


# ---------------------------
# APIs
# ---------------------------
class SchedulingSetupAPIView(APIView):
    """
    GET /api/v2/scheduling/setup/?project_id=<id>
    Returns purposes->phases->stages, structure tree, and users for that project.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        project_id = request.query_params.get("project_id")
        if not project_id:
            return Response({"detail": "project_id is required."}, status=status.HTTP_400_BAD_REQUEST)

        project = get_object_or_404(Project, pk=project_id)

        purposes_tree = build_purpose_phase_stage_tree(project.id)
        structure_tree = build_structure_tree(project.id)
        users_list = fetch_users_for_project(request, project.id)

        return Response({
            "project": {"id": project.id, "name": project.name},
            "purposes": purposes_tree,
            "structure": structure_tree,
            "users": users_list
        }, status=status.HTTP_200_OK)


class SchedulingCreateAPIView(APIView):
    """
    POST /api/v2/scheduling/
    Body:
      { "schedule": {...} }  OR  { "schedules": [{...}, {...}] }
    Creates Schedule + SchedulePerson + ScheduleMapping atomically.
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        ser = ScheduleBulkCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        items = ser.validated_data["schedules"]

        created = []
        with transaction.atomic():
            for item in items:
                # Resolve FK chain
                project = get_object_or_404(Project, pk=item["project_id"])
                purpose = get_object_or_404(Purpose, pk=item["purpose_id"], project=project)
                phase   = get_object_or_404(Phase,   pk=item["phase_id"],   project=project, purpose=purpose)
                stage   = get_object_or_404(Stage,   pk=item["stage_id"],   project=project, purpose=purpose, phase=phase)

                sched = Schedule(
                    project=project,
                    purpose=purpose,
                    phase=phase,
                    stage=stage,
                    start_date=item["start_date"],
                    end_date=item["end_date"],
                    remind_before_days=item.get("remind_before_days", 0),
                    is_active=item.get("is_active", True),
                    status=item.get("status", "PENDING"),
                    rejected_by_id=item.get("rejected_by_id"),
                    created_by=getattr(request.user, "id", None),
                )
                sched.full_clean()
                sched.save()

                # Assignees
                assignees_ids = list({int(u) for u in item.get("assignees", [])})
                if assignees_ids:
                    SchedulePerson.objects.bulk_create(
                        [SchedulePerson(schedule=sched, user_id=uid) for uid in assignees_ids],
                        ignore_conflicts=True
                    )

                # Mappings
                maps = [m for m in item.get("mappings", []) if isinstance(m, dict)]
                if maps:
                    ScheduleMapping.objects.bulk_create(
                        [
                            ScheduleMapping(
                                schedule=sched, mapping=m, created_by=getattr(request.user, "id", None)
                            ) for m in maps
                        ]
                    )

                created.append({
                    "schedule_id": sched.id,
                    "assignees_count": len(assignees_ids),
                    "mappings_count": len(maps),
                })

        return Response({"created": created, "count": len(created)}, status=status.HTTP_201_CREATED)


class SchedulingListAPIView(APIView):
    """
    GET /api/v2/scheduling/list/?project_id=<id>&status=PENDING&active=1&from=YYYY-MM-DD&to=YYYY-MM-DD&limit=100&offset=0
    Lists all schedules in a project (no special restrictions).
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        project_id = request.query_params.get("project_id")
        if not project_id:
            return Response({"detail": "project_id is required."}, status=status.HTTP_400_BAD_REQUEST)

        qs = Schedule.objects.filter(project_id=project_id)

        # status filter
        status_val = request.query_params.get("status")
        if status_val:
            qs = qs.filter(status=status_val.upper())

        # active filter
        active = request.query_params.get("active")
        if active in ("0", "1", "true", "false", "True", "False"):
            qs = qs.filter(is_active=active in ("1", "true", "True"))

        # date overlap filter
        date_from = request.query_params.get("from")
        date_to   = request.query_params.get("to")
        if date_from and date_to:
            qs = qs.filter(start_date__lte=date_to, end_date__gte=date_from)
        elif date_from:
            qs = qs.filter(end_date__gte=date_from)
        elif date_to:
            qs = qs.filter(start_date__lte=date_to)

        qs = qs.select_related("purpose", "phase", "stage").prefetch_related("assignees", "mappings")
        qs = qs.order_by("-start_date", "-id")

        try:
            limit = int(request.query_params.get("limit", 100))
            offset = int(request.query_params.get("offset", 0))
        except ValueError:
            return Response({"detail": "limit/offset must be integers."}, status=status.HTTP_400_BAD_REQUEST)

        total = qs.count()
        data = ScheduleDetailSerializer(
            qs[offset:offset+limit], many=True, context={"request": request}
        ).data

        return Response({
            "project_id": int(project_id),
            "total": total, "limit": limit, "offset": offset,
            "schedules": data
        }, status=status.HTTP_200_OK)


class SchedulingMyListAPIView(APIView):
    """
    GET /api/v2/scheduling/my/?project_id=<id>&status=PENDING&active=1&from=YYYY-MM-DD&to=YYYY-MM-DD&limit=100&offset=0
    Lists schedules for the current user: created_by==me OR I'm assigned.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user_id = getattr(request.user, "id", None)
        if not user_id:
            return Response({"detail": "Unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)

        project_id = request.query_params.get("project_id")
        if not project_id:
            return Response({"detail": "project_id is required."}, status=status.HTTP_400_BAD_REQUEST)

        qs = Schedule.objects.filter(project_id=project_id).filter(
            Q(created_by=user_id) | Q(assignees__user_id=user_id)
        ).distinct()

        status_val = request.query_params.get("status")
        if status_val:
            qs = qs.filter(status=status_val.upper())

        active = request.query_params.get("active")
        if active in ("0", "1", "true", "false", "True", "False"):
            qs = qs.filter(is_active=active in ("1", "true", "True"))

        date_from = request.query_params.get("from")
        date_to   = request.query_params.get("to")
        if date_from and date_to:
            qs = qs.filter(start_date__lte=date_to, end_date__gte=date_from)
        elif date_from:
            qs = qs.filter(end_date__gte=date_from)
        elif date_to:
            qs = qs.filter(start_date__lte=date_to)

        qs = qs.select_related("purpose", "phase", "stage").prefetch_related("assignees", "mappings")
        qs = qs.order_by("-start_date", "-id")

        try:
            limit = int(request.query_params.get("limit", 100))
            offset = int(request.query_params.get("offset", 0))
        except ValueError:
            return Response({"detail": "limit/offset must be integers."}, status=status.HTTP_400_BAD_REQUEST)

        total = qs.count()
        data = ScheduleDetailSerializer(
            qs[offset:offset+limit], many=True, context={"request": request}
        ).data

        return Response({
            "project_id": int(project_id),
            "user_id": user_id,
            "total": total, "limit": limit, "offset": offset,
            "schedules": data
        }, status=status.HTTP_200_OK)




class NextStageAPIView(APIView):
    def get(self, request, stage_id):
        try:
            current_stage = Stage.objects.get(id=stage_id)
        except Stage.DoesNotExist:
            return Response({"detail": "Stage not found"}, status=status.HTTP_404_NOT_FOUND)

        # Find next stage in same phase with higher sequence
        next_stage = Stage.objects.filter(
            phase=current_stage.phase,
            sequence__gt=current_stage.sequence,
            is_active=True
        ).order_by('sequence').first()

        if next_stage:
            return Response({
                "next_stage_id": next_stage.id,
                "phase_id": current_stage.phase.id,
                "message": "Next stage in current phase"
            })

        # No next stage in current phase, find next phase with higher sequence
        current_phase = current_stage.phase
        next_phase = Phase.objects.filter(
            project=current_phase.project,
            purpose=current_phase.purpose,
            sequence__gt=current_phase.sequence,
            is_active=True
        ).order_by('sequence').first()

        if next_phase:
            # Find lowest sequence stage in next phase
            lowest_stage = Stage.objects.filter(
                phase=next_phase,
                is_active=True
            ).order_by('sequence').first()

            if lowest_stage:
                return Response({
                    "next_stage_id": lowest_stage.id,
                    "phase_id": next_phase.id,
                    "message": "First stage in next phase"
                })
            else:
                return Response({
                    "detail": "No stages found in next phase",
                    "workflow_completed": False
                }, status=status.HTTP_200_OK)

        # No next phase -> workflow completed
        return Response({
            "workflow_completed": True,
            "message": "Workflow fully completed"
        })

class StageInfoAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, stage_id):
        try:
            stage = Stage.objects.select_related('phase', 'purpose', 'project').get(id=stage_id)
        except Stage.DoesNotExist:
            return Response({'detail': 'Stage not found'}, status=status.HTTP_404_NOT_FOUND)

        # If stage.purpose.name is a FK to ClientPurpose, use .name or str() as appropriate
        # Adjust as per your actual field names
        data = {
            "stage_id": stage.id,
            "stage_name": stage.name,
            "stage_sequence": stage.sequence,
            "phase_id": stage.phase.id if stage.phase else None,
            "phase_name": stage.phase.name if stage.phase else None,
            "purpose_id": stage.purpose.id if stage.purpose else None,
            "purpose_name":  stage.purpose.name.purpose.name if stage.purpose and stage.purpose.name and stage.purpose.name.purpose else None,
            "project_id": stage.project.id if stage.project else None,
            "project_name": stage.project.name if stage.project else None,
        }
        return Response(data, status=200)

class ActivateProjectPurposeView(APIView):
    permission_classes = [permissions.IsAuthenticated]  # Use your admin permission

    def post(self, request, project_id):
        purpose_id = request.data.get("purpose_id")
        if not purpose_id:
            return Response({"error": "purpose_id required"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            purpose = Purpose.objects.get(pk=purpose_id, project_id=project_id)
        except Purpose.DoesNotExist:
            return Response({"error": "Purpose not found for this project"}, status=status.HTTP_404_NOT_FOUND)
        Purpose.objects.filter(project_id=project_id).update(is_current=False)
        purpose.is_current = True
        purpose.save()
        return Response({"success": True, "activated_purpose_id": purpose_id})

    def get(self, request, project_id):
        current_purposes = Purpose.objects.filter(project_id=project_id, is_current=True)
        count = current_purposes.count()
        if count == 0:
            return Response({"detail": "No active purpose found for this project."}, status=status.HTTP_404_NOT_FOUND)
        elif count > 1:
            return Response({"detail": "Data integrity error: More than one active purpose found for this project!"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        # Exactly one active purpose
        serializer = PurposeSerializer(current_purposes.first())
        return Response(serializer.data)




from .serializers import ProjectDeepCustomSerializer

class ProjectNestedAPIView(APIView):
    def get(self, request, project_id):
        try:
            project = Project.objects.get(pk=project_id)
        except Project.DoesNotExist:
            return Response({'detail': 'Project not found.'}, status=status.HTTP_404_NOT_FOUND)
        serializer = ProjectDeepCustomSerializer(project)
        return Response(serializer.data, status=status.HTTP_200_OK)



class AllPurposeListCreateAPIView(generics.ListCreateAPIView):
    queryset = AllPurpose.objects.all()
    serializer_class = AllPurposeSerializer

    def perform_create(self, serializer):
        user_id = getattr(self.request.user, "id", None)
        serializer.save(created_by=user_id or 1)


class AllPurposeDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    queryset = AllPurpose.objects.all()
    serializer_class = AllPurposeSerializer
    permission_classes = [permissions.IsAuthenticated]



class ClientPurposeCreateAPIView(generics.CreateAPIView):
    serializer_class = ClientPurposeSerializer
    queryset = ClientPurpose.objects.all()

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        if serializer.is_valid():
            serializer.save(assigned_by=self.request.user.id)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        else:
            print(serializer.errors)  # Prints to your server console
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)





#class ProjectsByIdsAPIView(APIView):
#    permission_classes = [permissions.IsAuthenticated]  # or AllowAny if public

#    def post(self, request):
#        ids = request.data.get("ids")
#        if not ids or not isinstance(ids, list):
#            return Response({"detail": "List of ids required as 'ids'"}, status=400)
#        
#        projects = Project.objects.filter(id__in=ids)
#        data = ProjectSerializer(projects, many=True).data

        # Return as dict: {id: project_obj}
#        result = {str(item['id']): item for item in data}
#        return Response(result,status=200)

class ProjectsByIdsAPIView(APIView):

    def post(self, request):
        ids = request.data.get("ids")

        if not ids or not isinstance(ids, list):
            return Response(
                {"detail": "List of ids required as 'ids'"},
                status=400
            )

        projects = Project.objects.filter(id__in=ids)

        serializer = ProjectSerializer(
            projects,
            many=True,
            context={"request": request}
        )
        data = serializer.data

        # 🔹 collect org ids
        org_ids = list(set(
            p.organization_id for p in projects if p.organization_id
        ))

        debug = {
            "org_ids": org_ids,
            "calls": []
        }

        # 🔹 headers
        headers = {}
        token = request.headers.get("Authorization")
        if token:
            headers["Authorization"] = token if token.startswith("Bearer ") else f"Bearer {token}"

        # 🔹 fetch org logos
        org_logo_map = {}

        for org_id in org_ids:
            url = f"https://konstruct.world/organizations/organizations/{org_id}/"

            call_debug = {
                "org_id": org_id,
                "url": url
            }

            try:
                resp = requests.get(url, headers=headers, timeout=5)

                call_debug["status_code"] = resp.status_code

                if resp.status_code == 200:
                    org_data = resp.json()
                    logo = org_data.get("logo")

                    call_debug["logo"] = logo

                    if logo:
                        logo = request.build_absolute_uri(logo)

                    org_logo_map[org_id] = logo
                else:
                    call_debug["error"] = resp.text[:200]
                    org_logo_map[org_id] = None

            except Exception as e:
                call_debug["exception"] = str(e)
                org_logo_map[org_id] = None

            debug["calls"].append(call_debug)

        # 🔹 attach logo
        for item in data:
            org_id = item.get("organization_id")

            try:
                org_id = int(org_id) if org_id is not None else None
            except:
                org_id = None

            item["organization_logo"] = org_logo_map.get(org_id)

        result = {str(item['id']): item for item in data}

        # 🔥 TEMP: include debug info
        return Response({
            "data": result,
            "debug": debug
        }, status=200)


class ClientPurposeListAPIView(generics.ListAPIView):
    serializer_class = ClientPurposeSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        client_id = self.kwargs.get('client_id')
        return ClientPurpose.objects.filter(client_id=client_id, delete=False)


class ClientPurposeSoftDeleteAPIView(APIView):
    def patch(self, request, pk):
        try:
            obj = ClientPurpose.objects.get(pk=pk)
            obj.delete = True
            obj.save()
            return Response({'detail': 'deleted successfully'}, status=200)
        except ClientPurpose.DoesNotExist:
            return Response({'detail': 'Not found'}, status=404)

class CategoryTreeByProjectAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        project_id = request.query_params.get('project') or request.query_params.get('project_id')
        if not project_id or str(project_id).strip().lower() in ['undefined', 'null', 'none', '']:
            return Response({'detail': 'Missing project parameter'}, status=400)
        try:
            categories = Category.objects.filter(project_id=int(project_id))
        except (ValueError, TypeError):
            return Response({'detail': 'Invalid project parameter'}, status=400)
        serializer = CategoryTreeSerializer(categories, many=True)
        return Response(serializer.data)
    

class OrgProjectUserSummaryAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        org_ids = Project.objects.values_list('organization_id', flat=True).distinct()
        result = []

        for org_id in org_ids:
            org_data = {"org_id": org_id}
            projects = Project.objects.filter(organization_id=org_id)
            project_list = []
            user_ids = set()
            for project in projects:
                project_list.append({
                    "project_id": project.id,
                    "project_name": project.name,
                    "created_by": project.created_by
                })
                user_ids.add(project.created_by)
            users_data = []
            if user_ids:
                try:
                    resp = requests.get(
                        f"{USER_SERVICE_URL}/users/",
                        params={"ids": ','.join(map(str, user_ids))},
                        timeout=5
                    )
                    if resp.ok:
                        users_data = resp.json()
                except Exception:
                    pass

            org_data["projects"] = project_list
            org_data["project_count"] = len(project_list)
            org_data["user_ids"] = list(user_ids)
            org_data["users"] = users_data  

            result.append(org_data)
        return Response(result)



class CategorySimpleViewSet(viewsets.ModelViewSet):
    #queryset = Category.objects.all()
    serializer_class = CategorySimpleSerializer
    def get_queryset(self):

        queryset = Category.objects.all()

        project_id = self.request.query_params.get("project_id") or self.request.query_params.get("project")

        if project_id and str(project_id).strip().lower() not in ["undefined", "null", "none", ""]:
            try:
                queryset = queryset.filter(project=int(project_id))
            except (ValueError, TypeError):
                queryset = queryset.none()

        return queryset.order_by("name")

class UnitListAPIView(APIView):
    def get(self, request):
        filters = {}
        flat_id = request.query_params.get('flat_id')
        subzone_id = request.query_params.get('subzone_id')
        zone_id = request.query_params.get('zone_id')
        building_id = request.query_params.get('building_id')
        project_id = request.query_params.get('project_id')
        level_id = request.query_params.get('level_id')

        if flat_id:
            filters['id'] = flat_id
        if subzone_id:
            filters['subzone_id'] = subzone_id
        if zone_id:
            filters['zone_id'] = zone_id
        if building_id:
            filters['building_id'] = building_id
        if project_id:
            filters['project_id'] = project_id
        if level_id:
            filters['level_id'] = level_id

        if not filters:
            return Response({
                "error": "At least one identifier (flat_id, subzone_id, zone_id, building_id, project_id, level_id) is required."
            }, status=status.HTTP_400_BAD_REQUEST)

        flats = Flat.objects.filter(**filters).select_related('flattype').prefetch_related('flattype__rooms')

        response_data = []
        for flat in flats:
            rooms = []
            if flat.flattype:
                rooms = [
                    {"id": r.id, "name": r.rooms}
                    for r in flat.flattype.rooms.all()
                ]
            # Include all hierarchy for downstream microservices
            response_data.append({
                "unit_id": flat.id,
                "building_id": flat.building_id if flat.building_id else None,
                "zone_id": flat.zone_id if flat.zone_id else None,
                "subzone_id": flat.subzone_id if flat.subzone_id else None,
                "level_id": flat.level_id if flat.level_id else None,
                "project_id": flat.project_id,
                "rooms": rooms
            })

        return Response({
            "units": response_data
        }, status=status.HTTP_200_OK)


class CategoryLevel1SimpleViewSet(viewsets.ModelViewSet):
    queryset = CategoryLevel1.objects.all()
    serializer_class = CategoryLevel1SimpleSerializer

class CategoryLevel2SimpleViewSet(viewsets.ModelViewSet):
    queryset = CategoryLevel2.objects.all()
    serializer_class = CategoryLevel2SimpleSerializer

class CategoryLevel3SimpleViewSet(viewsets.ModelViewSet):
    queryset = CategoryLevel3.objects.all()
    serializer_class = CategoryLevel3SimpleSerializer

class CategoryLevel4SimpleViewSet(viewsets.ModelViewSet):
    queryset = CategoryLevel4.objects.all()
    serializer_class = CategoryLevel4SimpleSerializer

class CategoryLevel5SimpleViewSet(viewsets.ModelViewSet):
    queryset = CategoryLevel5.objects.all()
    serializer_class = CategoryLevel5SimpleSerializer

class CategoryLevel6SimpleViewSet(viewsets.ModelViewSet):
    queryset = CategoryLevel6.objects.all()
    serializer_class = CategoryLevel6SimpleSerializer

class BulkLevelZonesSubzonesCreateAPIView(APIView):
    def post(self, request):
        serializer = LevelZoneBulkCreateSerializer(data=request.data, many=True)
        if serializer.is_valid():
            serializer.save()
            return Response({"detail": "Zones and subzones created successfully."}, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    



from django.db import transaction
from rest_framework import viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response

from .models import Project
from .serializers import ProjectSerializer


from django.db import transaction
from rest_framework import viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response

from .models import Project
from .serializers import ProjectSerializer
"""

class ProjectViewSet(viewsets.ModelViewSet):
    queryset = Project.objects.all()
    serializer_class = ProjectSerializer
    permission_classes = [permissions.IsAuthenticated]

    # ----------------------------
    # Helpers
    # ----------------------------
    MAKER_FLAG_CANDIDATES = ("maker_to_chechker", "maker_to_checker", "Maker_to_checker")

    def _maker_attr(self, project: Project):
        for name in self.MAKER_FLAG_CANDIDATES:
            if hasattr(project, name):
                return name
        return None

    def _maker_value(self, project: Project):
        attr = self._maker_attr(project)
        return getattr(project, attr) if attr else None

    # ----------------------------
    # Standard create + serializer context
    # ----------------------------
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            # Keep your debug print if you like
            print("Validation Errors:", serializer.errors)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        self.perform_create(serializer)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        auth_header = self.request.headers.get('Authorization')
        token = None
        if auth_header and auth_header.startswith('Bearer '):
            token = auth_header.split(' ')[1]
        context['auth_token'] = token
        return context

    def destroy(self, request, *args, **kwargs):
        user = request.user
        is_super = (
            getattr(user, "superadmin", False) or
            getattr(user, "is_superuser", False) or
            getattr(user, "is_staff", False)
        )
        if not is_super:
            return Response(
                {"detail": "Only Super Admin can delete a project."},
                status=status.HTTP_403_FORBIDDEN,
            )

        project = self.get_object()
        project_id = project.id

        auth_header = request.headers.get("Authorization", "")
        headers = {"Authorization": auth_header} if auth_header else {}

        # 1. Best-effort cleanup across other microservices
        try:
            user_url = f"{USER_SERVICE_INTERNAL_BASE}/internal/projects/{project_id}/deep-delete/"
            requests.delete(user_url, headers=headers, timeout=5)
        except Exception as e:
            print(f"User service deep-delete skipped for project {project_id}: {e}")

        try:
            checklist_url = f"{CHECKLIST_SERVICE_INTERNAL_BASE}/internal/projects/{project_id}/deep-delete/"
            requests.delete(checklist_url, headers=headers, timeout=5)
        except Exception as e:
            print(f"Checklist service deep-delete skipped for project {project_id}: {e}")

        # 2. Delete project and all related database records (models cascade)
        project.delete()

        return Response(
            {"detail": "Project deleted successfully."},
            status=status.HTTP_200_OK,
        )

    # ----------------------------
    # Convenience: read current flags
    # ----------------------------
    @action(detail=True, methods=['get'], url_path='flags')
    def flags(self, request, pk=None):
        project = self.get_object()
        maker_val = self._maker_value(project)
        payload = {
            "id": project.id,
            "skip_supervisory": getattr(project, "skip_supervisory", None),
            "checklist_repoetory": getattr(project, "checklist_repoetory", None),
            # expose both keys for client compatibility; both show the same value
            "maker_to_checker": maker_val,
            "maker_to_chechker": maker_val,
        }
        return Response(payload, status=status.HTTP_200_OK)

    # ----------------------------
    # Enable both main flags (not touching maker flag)
    # ----------------------------
    @action(detail=True, methods=['post'], url_path='enable-all-flags')
    @transaction.atomic
    def enable_all_flags(self, request, pk=None):
        project = self.get_object()
        updated_fields = []

        if hasattr(project, "skip_supervisory") and not project.skip_supervisory:
            project.skip_supervisory = True
            updated_fields.append('skip_supervisory')

        if hasattr(project, "checklist_repoetory") and not project.checklist_repoetory:
            project.checklist_repoetory = True
            updated_fields.append('checklist_repoetory')

        if updated_fields:
            project.save(update_fields=updated_fields)

        return Response(
            {
                "id": project.id,
                "skip_supervisory": getattr(project, "skip_supervisory", None),
                "checklist_repoetory": getattr(project, "checklist_repoetory", None),
                "updated_fields": updated_fields,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=['post'], url_path='disable-all-flags')
    @transaction.atomic
    def disable_all_flags(self, request, pk=None):
        project = self.get_object()
        updated_fields = []

        if hasattr(project, "skip_supervisory") and project.skip_supervisory:
            project.skip_supervisory = False
            updated_fields.append('skip_supervisory')

        if hasattr(project, "checklist_repoetory") and project.checklist_repoetory:
            project.checklist_repoetory = False
            updated_fields.append('checklist_repoetory')

        if updated_fields:
            project.save(update_fields=updated_fields)

        return Response(
            {
                "id": project.id,
                "skip_supervisory": getattr(project, "skip_supervisory", None),
                "checklist_repoetory": getattr(project, "checklist_repoetory", None),
                "updated_fields": updated_fields,
            },
            status=status.HTTP_200_OK,
        )

    # ----------------------------
    # Skip Supervisory toggles
    # ----------------------------
    @action(detail=True, methods=['post'], url_path='enable-skip-supervisory')
    def enable_skip_supervisory(self, request, pk=None):
        project = self.get_object()
        if not getattr(project, "skip_supervisory", False):
            project.skip_supervisory = True
            project.save(update_fields=['skip_supervisory'])
        return Response({"id": project.id, "skip_supervisory": project.skip_supervisory}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='disable-skip-supervisory')
    def disable_skip_supervisory(self, request, pk=None):
        project = self.get_object()
        if getattr(project, "skip_supervisory", False):
            project.skip_supervisory = False
            project.save(update_fields=['skip_supervisory'])
        return Response({"id": project.id, "skip_supervisory": project.skip_supervisory}, status=status.HTTP_200_OK)

    # ----------------------------
    # Checklist Repoetory toggles
    # ----------------------------
    @action(detail=True, methods=['post'], url_path='enable-checklist-repoetory')
    def enable_checklist_repoetory(self, request, pk=None):
        project = self.get_object()
        if not getattr(project, "checklist_repoetory", False):
            project.checklist_repoetory = True
            project.save(update_fields=['checklist_repoetory'])
        return Response({"id": project.id, "checklist_repoetory": project.checklist_repoetory}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='disable-checklist-repoetory')
    def disable_checklist_repoetory(self, request, pk=None):
        project = self.get_object()
        if getattr(project, "checklist_repoetory", False):
            project.checklist_repoetory = False
            project.save(update_fields=['checklist_repoetory'])
        return Response({"id": project.id, "checklist_repoetory": project.checklist_repoetory}, status=status.HTTP_200_OK)

    # ----------------------------
    # Maker → Checker toggles (robust to field name)
    # ----------------------------
    @action(detail=True, methods=['post'], url_path='enable-maker-to-checker')
    def enable_maker_to_checker(self, request, pk=None):
        project = self.get_object()
        attr = self._maker_attr(project)
        if not attr:
            return Response({"detail": "Maker-to-checker flag not present on Project."},
                            status=status.HTTP_400_BAD_REQUEST)
        if not getattr(project, attr):
            setattr(project, attr, True)
            project.save(update_fields=[attr])
        return Response({"id": project.id, "maker_to_checker": getattr(project, attr)}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='disable-maker-to-checker')
    def disable_maker_to_checker(self, request, pk=None):
        project = self.get_object()
        attr = self._maker_attr(project)
        if not attr:
            return Response({"detail": "Maker-to-checker flag not present on Project."},
                            status=status.HTTP_400_BAD_REQUEST)
        if getattr(project, attr):
            setattr(project, attr, False)
            project.save(update_fields=[attr])
        return Response({"id": project.id, "maker_to_checker": getattr(project, attr)}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='set-maker-to-checker')
    def set_maker_to_checker(self, request, pk=None):
        POST body can be:
          {"value": true/false}  OR  {"maker_to_checker": true/false}  OR  {"maker_to_chechker": true/false}
        Boolean or string-ish truthy ("1","true","yes","y").
        project = self.get_object()
        attr = self._maker_attr(project)
        if not attr:
            return Response({"detail": "Maker-to-checker flag not present on Project."},
                            status=status.HTTP_400_BAD_REQUEST)

        raw = (request.data.get("value",
               request.data.get("maker_to_checker",
               request.data.get("maker_to_chechker"))))

        if raw is None:
            return Response({"detail": "Provide 'value' (bool) or 'maker_to_checker'/'maker_to_chechker'."},
                            status=status.HTTP_400_BAD_REQUEST)

        value = raw if isinstance(raw, bool) else str(raw).strip().lower() in ("1", "true", "yes", "y")
        if getattr(project, attr) != value:
            setattr(project, attr, value)
            project.save(update_fields=[attr])

        return Response({"id": project.id, "maker_to_checker": getattr(project, attr)}, status=status.HTTP_200_OK)

"""



class ProjectViewSet(viewsets.ModelViewSet):
    queryset = Project.objects.all()
    serializer_class = ProjectSerializer
    permission_classes = [permissions.IsAuthenticated]

    # ----------------------------
    # Helpers
    # ----------------------------
    MAKER_FLAG_CANDIDATES = ("maker_to_chechker", "maker_to_checker", "Maker_to_checker")

    def _maker_attr(self, project: Project):
        """
        Returns the actual attribute name present on the model
        for the maker->checker flag (handles your 'chechker' typo).
        """
        for name in self.MAKER_FLAG_CANDIDATES:
            if hasattr(project, name):
                return name
        return None

    def _maker_value(self, project: Project):
        attr = self._maker_attr(project)
        return getattr(project, attr) if attr else None

    # ----------------------------
    # Standard create + serializer context
    # ----------------------------
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            # Keep your debug print if you like
            print("Validation Errors:", serializer.errors)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        self.perform_create(serializer)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        auth_header = self.request.headers.get('Authorization')
        token = None
        if auth_header and auth_header.startswith('Bearer '):
            token = auth_header.split(' ')[1]
        context['auth_token'] = token
        return context

    def destroy(self, request, *args, **kwargs):
        user = request.user
        is_super = (
            getattr(user, "superadmin", False) or
            getattr(user, "is_superuser", False) or
            getattr(user, "is_staff", False)
        )
        if not is_super:
            return Response(
                {"detail": "Only Super Admin can delete a project."},
                status=status.HTTP_403_FORBIDDEN,
            )

        project = self.get_object()
        project_id = project.id

        auth_header = request.headers.get("Authorization", "")
        headers = {"Authorization": auth_header} if auth_header else {}

        # 1. Best-effort cleanup across other microservices
        try:
            user_url = f"{USER_SERVICE_INTERNAL_BASE}/internal/projects/{project_id}/deep-delete/"
            requests.delete(user_url, headers=headers, timeout=5)
        except Exception as e:
            print(f"User service deep-delete skipped for project {project_id}: {e}")

        try:
            checklist_url = f"{CHECKLIST_SERVICE_INTERNAL_BASE}/internal/projects/{project_id}/deep-delete/"
            requests.delete(checklist_url, headers=headers, timeout=5)
        except Exception as e:
            print(f"Checklist service deep-delete skipped for project {project_id}: {e}")

        # 2. Delete project and all related database records (models cascade)
        project.delete()

        return Response(
            {"detail": "Project deleted successfully."},
            status=status.HTTP_200_OK,
        )

    # ----------------------------
    # Convenience: read current flags
    # ----------------------------
    @action(detail=True, methods=['get'], url_path='flags')
    def flags(self, request, pk=None):
        project = self.get_object()
        maker_val = self._maker_value(project)
        payload = {
            "id": project.id,
            "skip_supervisory": getattr(project, "skip_supervisory", None),
            "checklist_repoetory": getattr(project, "checklist_repoetory", None),
            # expose both keys for client compatibility; both show the same value
            "maker_to_checker": maker_val,
            "maker_to_chechker": maker_val,
        }
        return Response(payload, status=status.HTTP_200_OK)

    # ----------------------------
    # Enable both main flags (not touching maker flag)
    # ----------------------------
    @action(detail=True, methods=['post'], url_path='enable-all-flags')
    @transaction.atomic
    def enable_all_flags(self, request, pk=None):
        project = self.get_object()
        updated_fields = []

        if hasattr(project, "skip_supervisory") and not project.skip_supervisory:
            project.skip_supervisory = True
            updated_fields.append('skip_supervisory')

        if hasattr(project, "checklist_repoetory") and not project.checklist_repoetory:
            project.checklist_repoetory = True
            updated_fields.append('checklist_repoetory')

        if updated_fields:
            project.save(update_fields=updated_fields)

        return Response(
            {
                "id": project.id,
                "skip_supervisory": getattr(project, "skip_supervisory", None),
                "checklist_repoetory": getattr(project, "checklist_repoetory", None),
                "updated_fields": updated_fields,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=['post'], url_path='disable-all-flags')
    @transaction.atomic
    def disable_all_flags(self, request, pk=None):
        project = self.get_object()
        updated_fields = []

        if hasattr(project, "skip_supervisory") and project.skip_supervisory:
            project.skip_supervisory = False
            updated_fields.append('skip_supervisory')

        if hasattr(project, "checklist_repoetory") and project.checklist_repoetory:
            project.checklist_repoetory = False
            updated_fields.append('checklist_repoetory')

        if updated_fields:
            project.save(update_fields=updated_fields)

        return Response(
            {
                "id": project.id,
                "skip_supervisory": getattr(project, "skip_supervisory", None),
                "checklist_repoetory": getattr(project, "checklist_repoetory", None),
                "updated_fields": updated_fields,
            },
            status=status.HTTP_200_OK,
        )

    # ----------------------------
    # Skip Supervisory toggles
    # ----------------------------
    @action(detail=True, methods=['post'], url_path='enable-skip-supervisory')
    def enable_skip_supervisory(self, request, pk=None):
        project = self.get_object()
        if not getattr(project, "skip_supervisory", False):
            project.skip_supervisory = True
            project.save(update_fields=['skip_supervisory'])
        return Response({"id": project.id, "skip_supervisory": project.skip_supervisory}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='disable-skip-supervisory')
    def disable_skip_supervisory(self, request, pk=None):
        project = self.get_object()
        if getattr(project, "skip_supervisory", False):
            project.skip_supervisory = False
            project.save(update_fields=['skip_supervisory'])
        return Response({"id": project.id, "skip_supervisory": project.skip_supervisory}, status=status.HTTP_200_OK)

    # ----------------------------
    # Checklist Repoetory toggles
    # ----------------------------
    @action(detail=True, methods=['post'], url_path='enable-checklist-repoetory')
    def enable_checklist_repoetory(self, request, pk=None):
        project = self.get_object()
        if not getattr(project, "checklist_repoetory", False):
            project.checklist_repoetory = True
            project.save(update_fields=['checklist_repoetory'])
        return Response({"id": project.id, "checklist_repoetory": project.checklist_repoetory}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='disable-checklist-repoetory')
    def disable_checklist_repoetory(self, request, pk=None):
        project = self.get_object()
        if getattr(project, "checklist_repoetory", False):
            project.checklist_repoetory = False
            project.save(update_fields=['checklist_repoetory'])
        return Response({"id": project.id, "checklist_repoetory": project.checklist_repoetory}, status=status.HTTP_200_OK)

    # ----------------------------
    # Maker → Checker toggles (robust to field name)
    # ----------------------------
    @action(detail=True, methods=['post'], url_path='enable-maker-to-checker')
    def enable_maker_to_checker(self, request, pk=None):
        project = self.get_object()
        attr = self._maker_attr(project)
        if not attr:
            return Response({"detail": "Maker-to-checker flag not present on Project."},
                            status=status.HTTP_400_BAD_REQUEST)
        if not getattr(project, attr):
            setattr(project, attr, True)
            project.save(update_fields=[attr])
        return Response({"id": project.id, "maker_to_checker": getattr(project, attr)}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='disable-maker-to-checker')
    def disable_maker_to_checker(self, request, pk=None):
        project = self.get_object()
        attr = self._maker_attr(project)
        if not attr:
            return Response({"detail": "Maker-to-checker flag not present on Project."},
                            status=status.HTTP_400_BAD_REQUEST)
        if getattr(project, attr):
            setattr(project, attr, False)
            project.save(update_fields=[attr])
        return Response({"id": project.id, "maker_to_checker": getattr(project, attr)}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='set-maker-to-checker')
    def set_maker_to_checker(self, request, pk=None):
        """
        POST body can be:
          {"value": true/false}  OR  {"maker_to_checker": true/false}  OR  {"maker_to_chechker": true/false}
        Boolean or string-ish truthy ("1","true","yes","y").
        """
        project = self.get_object()
        attr = self._maker_attr(project)
        if not attr:
            return Response({"detail": "Maker-to-checker flag not present on Project."},
                            status=status.HTTP_400_BAD_REQUEST)

        raw = (request.data.get("value",
               request.data.get("maker_to_checker",
               request.data.get("maker_to_chechker"))))

        if raw is None:
            return Response({"detail": "Provide 'value' (bool) or 'maker_to_checker'/'maker_to_chechker'."},
                            status=status.HTTP_400_BAD_REQUEST)

        value = raw if isinstance(raw, bool) else str(raw).strip().lower() in ("1", "true", "yes", "y")
        if getattr(project, attr) != value:
            setattr(project, attr, value)
            project.save(update_fields=[attr])

        return Response({"id": project.id, "maker_to_checker": getattr(project, attr)}, status=status.HTTP_200_OK)

    # ----------------------------
    # Site Geo-Fencing Actions
    # ----------------------------
    def _is_admin(self, user):
        if not user or not getattr(user, 'is_authenticated', False):
            return False
        if getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False) or getattr(user, 'superadmin', False):
            return True
        if getattr(user, 'is_client', False) or getattr(user, 'is_manager', False):
            return True
        if str(getattr(user, 'user_type', '')).upper() == "INTERNAL":
            return True
        username = str(getattr(user, 'username', '')).lower()
        email = str(getattr(user, 'email', '')).lower()
        if 'admin' in username or 'admin' in email:
            return True
        roles = getattr(user, 'roles', []) or []
        if isinstance(roles, str):
            roles = [roles]
        if any(str(r).lower() in ("admin", "super admin", "superadmin") for r in roles):
            return True
        token = getattr(user, 'token_payload', {}) or {}
        accesses = token.get('accesses', []) if isinstance(token, dict) else []
        for acc in accesses:
            acc_roles = acc.get('roles', []) if isinstance(acc, dict) else []
            if any(str(r).lower() in ("admin", "super admin", "superadmin") for r in acc_roles):
                return True
        return getattr(user, 'has_access', True)

    @action(detail=True, methods=['get', 'put', 'patch'], url_path='geofence')
    def geofence(self, request, pk=None):
        project = self.get_object()

        if request.method == 'GET':
            serializer = SiteGeoFenceSerializer(project)
            return Response(serializer.data, status=status.HTTP_200_OK)

        # PUT/PATCH requires Admin / Super Admin
        user = request.user
        if not self._is_admin(user):
            return Response(
                {"detail": "Admin authorization required to modify site geo-fence configuration."},
                status=status.HTTP_403_FORBIDDEN
            )

        serializer = SiteGeoFenceUpdateSerializer(data=request.data, partial=True)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        validated_data = serializer.validated_data
        updated_fields = []

        if 'latitude' in validated_data:
            project.latitude = validated_data['latitude']
            updated_fields.append('latitude')

        if 'longitude' in validated_data:
            project.longitude = validated_data['longitude']
            updated_fields.append('longitude')

        if 'geofence_radius' in validated_data:
            project.geofence_radius = validated_data['geofence_radius']
            updated_fields.append('geofence_radius')

        if 'geofence_enabled' in validated_data:
            project.geofence_enabled = validated_data['geofence_enabled']
            updated_fields.append('geofence_enabled')

        user_id = getattr(user, 'id', None) or getattr(user, 'user_id', None)
        if user_id:
            project.updated_by = user_id
            updated_fields.append('updated_by')

        project.save(update_fields=updated_fields)
        return Response(SiteGeoFenceSerializer(project).data, status=status.HTTP_200_OK)

    @action(detail=False, methods=['get'], url_path='geofence-overview')
    def geofence_overview(self, request):
        """
        Returns geofence configuration overview for all projects/sites.
        """
        projects = self.get_queryset()
        org_id = request.query_params.get('organization_id') or request.query_params.get('org_id')
        if org_id:
            try:
                projects = projects.filter(organization_id=int(org_id))
            except ValueError:
                pass

        serializer = SiteGeoFenceSerializer(projects, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='validate-location')
    def validate_location(self, request, pk=None):
        """
        Server-side validation of user GPS against the site geofence.
        Body: { "latitude": float, "longitude": float, "accuracy": float (optional) }
        """
        project = self.get_object()

        # If geofence is disabled or not configured on this project, bypass validation
        if not project.geofence_enabled:
            return Response({
                "allowed": True,
                "status": "SITE_GEOFENCE_DISABLED",
                "message": f"Site geo-fencing is disabled for {project.name}.",
                "distance": None,
                "radius": project.geofence_radius,
                "site_id": project.id,
                "site_name": project.name,
            }, status=status.HTTP_200_OK)

        if not project.is_geofence_configured:
            return Response({
                "allowed": True,
                "status": "SITE_GEOFENCE_NOT_CONFIGURED",
                "message": f"Site location has not been configured for {project.name}.",
                "distance": None,
                "radius": project.geofence_radius,
                "site_id": project.id,
                "site_name": project.name,
            }, status=status.HTTP_200_OK)

        lat = request.data.get('latitude')
        lon = request.data.get('longitude')
        accuracy = request.data.get('accuracy')

        if lat is None or lon is None:
            return Response(
                {"detail": "Both 'latitude' and 'longitude' are required."},
                status=status.HTTP_400_BAD_REQUEST
            )

        result = validate_site_location(
            user=request.user,
            site_or_project_id=project.id,
            latitude=lat,
            longitude=lon,
            accuracy=accuracy,
            enforce_user_access=True
        )

        return Response(result, status=status.HTTP_200_OK)

    # ----------------------------
    # Deep delete project across services
    # ----------------------------
    @action(detail=True, methods=['post'], url_path='deep-delete')
    @transaction.atomic
    def deep_delete(self, request, pk=None):
        """
        🔴 Deep delete a project across services.

        POST /projects/<id>/deep-delete/

        Optional body:
        {
          "delete_organization": true / false
        }
        """
        project = self.get_object()
        user = request.user

        # Only staff / SUPERADMIN
        if not getattr(user, "is_staff", False):
            return Response(
                {"detail": "Only SUPERADMIN can use deep-delete on projects."},
                status=status.HTTP_403_FORBIDDEN,
            )

        project_id = project.id
        org_id = project.organization_id
        delete_org = bool(request.data.get("delete_organization", False))

        # Forward auth header
        auth_header = request.headers.get("Authorization", "")
        headers = {}
        if auth_header:
            headers["Authorization"] = auth_header

        service_results = {}

        # ---------- 1) User service ----------
        user_url = f"{USER_SERVICE_INTERNAL_BASE}/internal/projects/{project_id}/deep-delete/"
        try:
            resp = requests.delete(user_url, headers=headers, timeout=15)
            try:
                body = resp.json()
            except Exception:
                body = resp.text

            service_results["user_service"] = {
                "url": user_url,
                "status_code": resp.status_code,
                "body": body,
            }

            if resp.status_code >= 400:
                return Response(
                    {
                        "detail": "User service deep-delete failed.",
                        "services": service_results,
                    },
                    status=status.HTTP_502_BAD_GATEWAY,
                )
        except Exception as e:
            service_results["user_service"] = {
                "url": user_url,
                "error": str(e),
            }
            return Response(
                {
                    "detail": "Error calling User service deep-delete.",
                    "services": service_results,
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        # ---------- 2) Checklist service ----------
        checklist_url = f"{CHECKLIST_SERVICE_INTERNAL_BASE}/internal/projects/{project_id}/deep-delete/"
        try:
            resp = requests.delete(checklist_url, headers=headers, timeout=30)
            try:
                body = resp.json()
            except Exception:
                body = resp.text

            service_results["checklist_service"] = {
                "url": checklist_url,
                "status_code": resp.status_code,
                "body": body,
            }

            if resp.status_code >= 400:
                return Response(
                    {
                        "detail": "Checklist service deep-delete failed.",
                        "services": service_results,
                    },
                    status=status.HTTP_502_BAD_GATEWAY,
                )
        except Exception as e:
            service_results["checklist_service"] = {
                "url": checklist_url,
                "error": str(e),
            }
            return Response(
                {
                    "detail": "Error calling Checklist service deep-delete.",
                    "services": service_results,
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        # ---------- 3) (Optional) Org service ----------
        org_deleted = False
        if delete_org and org_id:
            org_url = f"{ORG_SERVICE_INTERNAL_BASE}/internal/organizations/{org_id}/deep-delete/"
            try:
                resp = requests.delete(org_url, headers=headers, timeout=30)
                try:
                    body = resp.json()
                except Exception:
                    body = resp.text

                service_results["organization_service"] = {
                    "url": org_url,
                    "status_code": resp.status_code,
                    "body": body,
                }

                if resp.status_code >= 400:
                    return Response(
                        {
                            "detail": "Organization deep-delete failed.",
                            "services": service_results,
                        },
                        status=status.HTTP_502_BAD_GATEWAY,
                    )
                org_deleted = True
            except Exception as e:
                service_results["organization_service"] = {
                    "url": org_url,
                    "error": str(e),
                }
                return Response(
                    {
                        "detail": "Error calling Organization service deep-delete.",
                        "services": service_results,
                    },
                    status=status.HTTP_502_BAD_GATEWAY,
                )

        # ---------- 4) Delete project in this DB ----------
        project.delete()

        return Response(
            {
                "detail": "Project deep-deleted successfully across services.",
                "project_id": project_id,
                "organization_id": org_id if delete_org else None,
                "organization_deleted": org_deleted,
                "services": service_results,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=['get'], url_path='project-name-id')
    def project_name_id(self, request):
        projects = Project.objects.all().only("id", "name")
        serializer = ProjectNameIdSerializer(projects, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

from rest_framework import status

class PurposeViewSet(viewsets.ModelViewSet):
    queryset = Purpose.objects.all()
    serializer_class = PurposeSerializer
    permission_classes = [permissions.IsAuthenticated]

    #def create(self, request, *args, **kwargs):
    #    project_id = request.data.get('project')
    #    if not project_id:
    #        return Response({'error': 'Project is required'}, status=status.HTTP_400_BAD_REQUEST)

    #    existing_purpose_count = Purpose.objects.filter(project_id=project_id).count()
    #    set_is_current = (existing_purpose_count == 0)

    #     data = request.data.copy()
    #    if set_is_current:
    #        data['is_current'] = True

    #    serializer = self.get_serializer(data=data)
    #    if not serializer.is_valid():

     #       print("Validation Errors:") 

    @action(detail=False, methods=['get'], url_path='by-purpose')
    def by_purpose(self, request):
        client_purpose_id = request.query_params.get('client_purpose_id')
        project_id = request.query_params.get('project_id')

        if not client_purpose_id or not project_id:
            return Response(
                {"error": "client_purpose_id and project_id are required"},
                status=400
            )

        try:
            purpose = Purpose.objects.get(
                name_id=client_purpose_id,
                project_id=project_id
            )
        except Purpose.DoesNotExist:
            return Response(
                {"error": "Purpose not found for given client_purpose_id and project"},
                status=404
            )

        queryset = self.get_queryset().filter(
            purpose_id=purpose.id,
            project_id=project_id
        )

        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    def get_queryset(self):
        queryset = Purpose.objects.all()
        
        project_id = self.request.query_params.get('project_id')
    
        if project_id:
            queryset = queryset.filter(project_id=project_id)
    
        return queryset
    def create(self, request, *args, **kwargs):
        project_id = request.data.get('project')
    
        if not project_id:
            return Response(
                {'error': 'Project is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
    
        existing_purpose_count = Purpose.objects.filter(
            project_id=project_id
        ).count()
    
        set_is_current = (existing_purpose_count == 0)
    
        data = request.data.copy()
    
        if set_is_current:
            data['is_current'] = True
    
        serializer = self.get_serializer(data=data)
    
        if not serializer.is_valid():
            print("Validation Errors:", serializer.errors)
    
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST
            )
    
        serializer.save()
    
        return Response(
            serializer.data,
            status=status.HTTP_201_CREATED
        )


class PhaseViewSet(viewsets.ModelViewSet):
    queryset = Phase.objects.all()
    serializer_class = PhaseSerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            print("Validation Errors:", serializer.errors)
            return Response(serializer.errors, status=400)
        self.perform_create(serializer)
        return Response(serializer.data, status=201)

    @action(detail=False, methods=['get'], url_path='by-purpose/(?P<purpose_id>[^/.]+)')
    def by_purpose(self, request, purpose_id=None):
        phases = self.get_queryset().filter(purpose_id=purpose_id)
        serializer = self.get_serializer(phases, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='by-client-purpose')
    def by_client_purpose(self, request):
        client_purpose_id = request.query_params.get('client_purpose_id')
        project_id = request.query_params.get('project_id')

        if not client_purpose_id or not project_id:
            return Response(
                {"error": "client_purpose_id and project_id are required"},
                status=400
            )

        try:
            purpose = Purpose.objects.get(
                name_id=client_purpose_id,
                project_id=project_id
            )
        except Purpose.DoesNotExist:
            return Response(
                {"error": "No Purpose found for this client purpose in this project"},
                status=404
            )

        queryset = Phase.objects.filter(purpose_id=purpose.id)

        serializer = self.get_serializer(queryset, many=True)

        return Response(serializer.data)

class StageViewSet(viewsets.ModelViewSet):
    queryset = Stage.objects.all()
    serializer_class = StageSerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            print("Validation Errors:", serializer.errors)
            return Response(serializer.errors, status=400)
        self.perform_create(serializer)
        return Response(serializer.data, status=201)

    @action(detail=False, methods=['get'], url_path='by-context')
    def by_context(self, request):
        project_id = request.query_params.get('project_id')
        purpose_id = request.query_params.get('purpose_id')
        phase_id = request.query_params.get('phase_id')

        if not project_id or not purpose_id or not phase_id:
            return Response(
                {"error": "project_id, purpose_id and phase_id are required"},
                status=400
            )

        queryset = self.get_queryset().filter(
            project_id=project_id,
            purpose_id=purpose_id,
            phase_id=phase_id
        )

        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data) 


class BuildingViewSet(viewsets.ModelViewSet):
    queryset = Building.objects.all()
    serializer_class = BuildingSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        queryset = super().get_queryset()
    
        project_id = self.request.query_params.get("project_id")
        building_id = self.request.query_params.get("building_id")
    
        # Filter by project
        if project_id:
            queryset = queryset.filter(project_id=project_id)
    
        # Filter specific tower
        if building_id:
            queryset = queryset.filter(id=building_id)
    
        return queryset

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            print("Validation Errors:", serializer.errors)
            return Response(serializer.errors, status=400)
        self.perform_create(serializer)
        return Response(serializer.data, status=201)


#class LevelViewSet(viewsets.ModelViewSet):
#    queryset = Level.objects.all()
#    serializer_class = LevelSerializer
#    permission_classes = [permissions.IsAuthenticated]

#    def create(self, request, *args, **kwargs):
#        serializer = self.get_serializer(data=request.data)
#        if not serializer.is_valid():
#            print("Validation Errors:", serializer.errors)
#            return Response(serializer.errors, status=400)
#        self.perform_create(serializer)
#        return Response(serializer.data, status=201)

class LevelViewSet(viewsets.ModelViewSet):
    queryset = Level.objects.all()
    serializer_class = LevelSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        queryset = super().get_queryset()

        project_id = self.request.query_params.get("project_id")
        building_id = self.request.query_params.get("building_id")
        level_id = self.request.query_params.get("level_id")

        # Project filter
        if project_id:
            queryset = queryset.filter(building__project_id=project_id)

        # Tower filter
        if building_id:
            queryset = queryset.filter(building_id=building_id)

        # Specific floor filter
        if level_id:
            queryset = queryset.filter(id=level_id)

        return queryset

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)

        if not serializer.is_valid():
            print("Validation Errors:", serializer.errors)
            return Response(serializer.errors, status=400)

        self.perform_create(serializer)

        return Response(serializer.data, status=201)

class ZoneViewSet(viewsets.ModelViewSet):
    queryset = Zone.objects.all()
    serializer_class = ZoneSerializer
    permission_classes = [permissions.IsAuthenticated]
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            print("Validation Errors:", serializer.errors)
            return Response(serializer.errors, status=400)
        self.perform_create(serializer)
        return Response(serializer.data, status=201)

class FlattypeViewSet(viewsets.ModelViewSet):
    queryset = Flattype.objects.all()
    serializer_class = FlattypeSerializer
    permission_classes = [permissions.IsAuthenticated]
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            print("Validation Errors:", serializer.errors)
            return Response(serializer.errors, status=400)
        self.perform_create(serializer)
        return Response(serializer.data, status=201)


import traceback
#class FlatViewSet(viewsets.ModelViewSet):
#    queryset = Flat.objects.all()
#    serializer_class = FlatSerializer
#    permission_classes = [permissions.IsAuthenticated]

#    def create(self, request, *args, **kwargs):
#        serializer = self.get_serializer(data=request.data)
#        if not serializer.is_valid():
#            print("Validation Errors:", serializer.errors)
#            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
#        try:
#            self.perform_create(serializer)
#            return Response(serializer.data, status=status.HTTP_201_CREATED)
#        except Exception as e:
#            print("Exception occurred while saving Flat:", str(e))
#            traceback.print_exc()  # This prints the full stack trace
#            return Response(
#                {"error": "Internal Server Error", "details": str(e)},
#                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
#            )

class FlatViewSet(viewsets.ModelViewSet):
    queryset = Flat.objects.all()
    serializer_class = FlatSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        queryset = super().get_queryset()

        project_id = self.request.query_params.get("project_id")
        building_id = self.request.query_params.get("building_id")
        level_id = self.request.query_params.get("level_id")
        flat_id = self.request.query_params.get("flat_id")

        # Project filter
        if project_id:
            queryset = queryset.filter(project_id=project_id)

        # Tower filter
        if building_id:
            queryset = queryset.filter(building_id=building_id)

        # Floor filter
        if level_id:
            queryset = queryset.filter(level_id=level_id)

        # Specific flat
        if flat_id:
            queryset = queryset.filter(id=flat_id)

        return queryset

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)

        if not serializer.is_valid():
            print("Validation Errors:", serializer.errors)
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            self.perform_create(serializer)

            return Response(
                serializer.data,
                status=status.HTTP_201_CREATED
            )

        except Exception as e:
            print("Exception occurred while saving Flat:", str(e))
            traceback.print_exc()

            return Response(
                {
                    "error": "Internal Server Error",
                    "details": str(e)
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

class PurposeListByProject(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, project_id):
        purpose = Purpose.objects.filter(project__id=project_id)
        serializer = PurposeSerializer(purpose, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)



class PhaseListByProject(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, project_id):
        phases = Phase.objects.filter(project__id=project_id)
        serializer = PhaseSerializer(phases, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

class PhaseLightweightListAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, project_id):

        phases = Phase.objects.filter(
            project_id=project_id
        ).select_related(
            'purpose__name__purpose'
        )

        serializer = PhasePurposeLightweightSerializer(
            phases,
            many=True
        )

        return Response(serializer.data, status=status.HTTP_200_OK)

class PhaseCreateView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = PhaseSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class StageListByProject(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, project_id):
        stage = Stage.objects.filter(phase__project__id=project_id)
        serializer = StageSerializer(stage, many=True)
        print(serializer.data)
        return Response(serializer.data, status=status.HTTP_200_OK)

class PurposeListByProject(APIView):
    def get(self, request, project_id):
        purposes = Purpose.objects.filter(project_id=project_id)
        serializer = PurposeSerializer(purposes, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

class PhaseListByProject(APIView):
    def get(self, request, project_id):
        phases = Phase.objects.filter(project_id=project_id)
        serializer = PhaseSerializer(phases, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

# Stages by Phase
class StageListByPhase(APIView):
    def get(self, request, phase_id):
        stages = Stage.objects.filter(phase_id=phase_id)
        serializer = StageSerializer(stages, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

class StageListByPhaseId(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, phase_id):

        stages = Stage.objects.filter(
            phase_id=phase_id
        ).select_related('phase')

        serializer = StagePhaseLightweightSerializer(
            stages,
            many=True
        )

        return Response(
            serializer.data,
            status=status.HTTP_200_OK
        )

# Buildings by Project
class BuildingListByProject(APIView):
    def get(self, request, project_id):
        # print(project_id,'projectiddd')
        buildings = Building.objects.filter(project_id=project_id)
        serializer = BuildingSerializer(buildings, many=True)
        # print(serializer.data)
        return Response(serializer.data, status=status.HTTP_200_OK)

class BuildingListByProjectId(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, project_id):

        buildings = Building.objects.filter(
            project_id=project_id
        )

        serializer = BuildingLightweightSerializer(
            buildings,
            many=True
        )

        return Response(
            serializer.data,
            status=status.HTTP_200_OK
        )

# Levels by Building
class LevelListByBuilding(APIView):
    def get(self, request, building_id):
        levels = Level.objects.filter(building_id=building_id)
        serializer = LevelSerializer(levels, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

# Zones by Building
class ZoneListByBuilding(APIView):
    def get(self, request, building_id):
        zones = Zone.objects.filter(building_id=building_id)
        serializer = ZoneSerializer(zones, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

# Zones by Level
class ZoneListByLevel(APIView):
    def get(self, request, level_id):
        zones = Zone.objects.filter(level_id=level_id)
        serializer = ZoneSerializer(zones, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

# Flattype by Project
class FlattypeListByProject(APIView):
    def get(self, request, project_id):
        flattypes = Flattype.objects.filter(project_id=project_id)
        serializer = FlattypeSerializer(flattypes, many=True)
        print(serializer.data)
        return Response(serializer.data, status=status.HTTP_200_OK)

class FLatssbyProjectId(APIView):
    def get(self,request,project_id):
        flats=Flat.objects.filter(project=project_id)
        serizlizer=FlatSerializer(flats,many=True)
        print(serizlizer.data)
        return Response(serizlizer.data,status=status.HTTP_200_OK)

# Flat by Building
class FlatListByBuilding(APIView):
    def get(self, request, building_id):
        flats = Flat.objects.filter(building_id=building_id)
        serializer = FlatSerializer(flats, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

# Flat by Level
class FlatListByLevel(APIView):
    def get(self, request, level_id):
        flats = Flat.objects.filter(level_id=level_id)
        serializer = FlatSerializer(flats, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

class FlatListByLevelId(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, level_id):

        flats = Flat.objects.filter(
            level_id=level_id
        ).select_related('flattype')

        serializer = FlatLightweightSerializer(
            flats,
            many=True
        )

        return Response(
            serializer.data,
            status=status.HTTP_200_OK
        )

# Flat by Flattype
class FlatListByFlattype(APIView):
    def get(self, request, flattype_id):
        flats = Flat.objects.filter(flattype_id=flattype_id)
        serializer = FlatSerializer(flats, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)
    

# class GetProjectsByUser(APIView):
#     def get(self, request):
#         user_id = request.GET.get('user_id')
#         if not user_id:
#             return Response({"error": "user_id is required"}, status=status.HTTP_400_BAD_REQUEST)
        
#         projects = Project.objects.filter(created_by=user_id)
#         serializer = ProjectSerializer(projects, many=True)
#         print(serializer.data)
#         return Response(serializer.data, status=status.HTTP_200_OK)
    
class GetProjectsByUser(APIView):
    permission_classes = [IsAuthenticated]  

    def get(self, request):
        user = request.user 
        projects = Project.objects.filter(created_by=user.id) 
        serializer = ProjectSerializer(projects, many=True, context={'request': request})
        return Response(serializer.data, status=status.HTTP_200_OK)

"""

class GetProjectsByUser(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        org_id = getattr(user, "org", None) or getattr(user, "org_id", None)

        if org_id:
            # ✅ org-based access: user ke org ke saare projects
            projects = Project.objects.filter(organization_id=org_id)
        else:
            # fallback: sirf jo khud ne banaye
            projects = Project.objects.filter(created_by=user.id)

        serializer = ProjectSerializer(projects, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)
"""
"""

class GetProjectsByUser(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user

        # 🔍 Debug – dekhna hai kaun user aa raha hai
        print(
            "🔹 GetProjectsByUser HIT | id=",
            getattr(user, "id", None),
            "| org=",
            getattr(user, "org", None),
            "| is_manager=",
            getattr(user, "is_manager", None),
            "| is_client=",
            getattr(user, "is_client", None),
        )

        # ✅ SPECIAL CASE: tumhara admin (id=555) → org=169 ke saare projects
        if getattr(user, "id", None) == 555:
            projects = Project.objects.filter(organization_id=169)

        else:
            # 🔁 Baaki sab ke liye purana behaviour: jisne banaya uske projects
            projects = Project.objects.filter(created_by=getattr(user, "id", None))

        data = ProjectSerializer(projects, many=True).data

        print(
            "🔹 Returning",
            len(data),
            "projects for user",
            getattr(user, "id", None),
        )

        return Response(data, status=status.HTTP_200_OK)


"""

    

class BuildingWithLevelsByProject(APIView):
    def get(self, request, project_id):
        buildings = Building.objects.filter(project_id=project_id)
        serializer = BuildingWithLevelsSerializer(buildings, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)
    
class BuildingsWithLevelsAndZonesByProject(APIView):
    def get(self, request, project_id):
        buildings = Building.objects.filter(project_id=project_id)
        serializer = BuildingWithLevelsAndZonesSerializer(buildings, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)
    

class NestedBuildingCreateView(APIView):
    def post(self, request, *args, **kwargs):
        serializer = BuildingWithLevelsAndZonesSerializer(data=request.data, many=True)
        if serializer.is_valid():
            serializer.save() 
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class SubzoneViewSet(viewsets.ModelViewSet):
    queryset = Subzone.objects.all()
    serializer_class = SubzoneSerializer

    @action(detail=True, methods=['get'])
    def subzones(self, request, pk=None):
        subzones = Subzone.objects.filter(zone_id=pk)
        serializer = SubzoneSerializer(subzones, many=True)
        return Response(serializer.data)




class BulkLevelZonesSubzonesCreateAPIView(APIView):
    def post(self, request):
        serializer = LevelZoneBulkCreateSerializer(data=request.data, many=True)
        if serializer.is_valid():
            serializer.save()
            return Response({"detail": "Zones and subzones created successfully."}, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    

#class RoomViewSet(viewsets.ModelViewSet):
#    queryset = Rooms.objects.all()
#    serializer_class = RoomSerializer
#
#    def create(self, request, *args, **kwargs):
#        serializer = self.get_serializer(data=request.data)
#        if not serializer.is_valid():
#            print("Validation Errors:", serializer.errors)
#            return Response(serializer.errors, status=400)
#        self.perform_create(serializer)
#        return Response(serializer.data, status=201)
#    
#    @action(detail=False, methods=['get'])
#    def by_project(self, request):
#        project_id = request.query_params.get('project_id')
#        if not project_id:
#            return Response({"error": "project_id is required."}, status=400)
#        rooms = Rooms.objects.filter(Project_id=project_id)
#        serializer = self.get_serializer(rooms, many=True)
#        return Response(serializer.data)
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework import status

class RoomViewSet(viewsets.ModelViewSet):
    queryset = Rooms.objects.all()
    serializer_class = RoomSerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            print("Validation Errors:", serializer.errors)
            return Response(serializer.errors, status=400)
        self.perform_create(serializer)
        return Response(serializer.data, status=201)

    @action(detail=False, methods=['get'])
    def by_project(self, request):
        project_id = request.query_params.get('project_id')
        if not project_id:
            return Response({"error": "project_id is required."}, status=400)

        rooms = Rooms.objects.filter(Project_id=project_id)
        serializer = self.get_serializer(rooms, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='by-flat/(?P<flat_id>[^/.]+)')
    def by_flat(self, request, flat_id=None):
        try:
            flat = Flat.objects.select_related("flattype").prefetch_related("flattype__rooms").get(id=flat_id)
        except Flat.DoesNotExist:
            return Response({"error": "Flat not found."}, status=status.HTTP_404_NOT_FOUND)

        if not flat.flattype:
            return Response(
                {"error": "This flat has no flattype assigned.", "flat_id": flat.id},
                status=status.HTTP_400_BAD_REQUEST,
            )

        rooms = flat.flattype.rooms.all()
        serializer = self.get_serializer(rooms, many=True)

        return Response({
            "flat_id": flat.id,
            "flat_number": flat.number,
            "flattype_id": flat.flattype.id,
            "flattype_name": flat.flattype.type_name,
            "rooms": serializer.data,
        }, status=status.HTTP_200_OK)

class CreatedByMixin:
    def perform_create(self, serializer):
      	  serializer.save(created_by=self.request.user.id)


#class CategoryViewSet(viewsets.ModelViewSet):
#    serializer_class = CategorySerializer
#    permission_classes = [IsAuthenticated]
#
#    def get_queryset(self):
#        """
#        Default: Only return categories created by the current user.
#        """
#        return Category.objects.filter(created_by=self.request.user.id)
#
#    @action(detail=True, methods=['get'], url_path='detail')
#    def get_category_detail(self, request, pk=None):
#        """
#        Custom action: Get category by ID (ignores created_by filter)
#        Example: /categories/<id>/detail/
#        """
#        category = Category.objects.filter(pk=pk).first()
#        if not category:
#            return Response({"error": "Category not found"}, status=404)
#
#        serializer = self.get_serializer(category)
#        return Response(serializer.data)

from django.db.models import Q

class CategoryViewSet(viewsets.ModelViewSet):
    serializer_class = CategorySerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        project_id = self.request.query_params.get("project_id")

        queryset = Category.objects.all()

        if project_id:
            queryset = queryset.filter(project_id=project_id)

        queryset = queryset.filter(
            Q(created_by=self.request.user.id) | Q(created_by__isnull=True)
        )

        return queryset.order_by("name")

    @action(detail=True, methods=['get'], url_path='detail')
    def get_category_detail(self, request, pk=None):
        category = Category.objects.filter(pk=pk).first()
        if not category:
            return Response({"error": "Category not found"}, status=404)

        serializer = self.get_serializer(category)
        return Response(serializer.data)

#class CategoryViewSet(CreatedByMixin, viewsets.ModelViewSet):
#    serializer_class = CategorySerializer
#    permission_classes = [IsAuthenticated]
#
#    def get_queryset(self):
#        return Category.objects.filter(created_by=self.request.user.id)

class CategoryLevel1ViewSet(CreatedByMixin, viewsets.ModelViewSet):
    serializer_class = CategoryLevel1Serializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        queryset = CategoryLevel1.objects.filter(created_by=self.request.user.id)
        category_id = self.request.query_params.get('category')
        if category_id:
            queryset = queryset.filter(category_id=category_id)
        return queryset

class CategoryLevel2ViewSet(CreatedByMixin, viewsets.ModelViewSet):
    serializer_class = CategoryLevel2Serializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        queryset = CategoryLevel2.objects.filter(created_by=self.request.user.id)
        level1_id = self.request.query_params.get('category_level1')
        if level1_id:
            queryset = queryset.filter(category_level1_id=level1_id)
        return queryset

class CategoryLevel3ViewSet(CreatedByMixin, viewsets.ModelViewSet):
    serializer_class = CategoryLevel3Serializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        queryset = CategoryLevel3.objects.filter(created_by=self.request.user.id)
        level2_id = self.request.query_params.get('category_level2')
        if level2_id:
            queryset = queryset.filter(category_level2_id=level2_id)
        return queryset

class CategoryLevel4ViewSet(CreatedByMixin, viewsets.ModelViewSet):
    serializer_class = CategoryLevel4Serializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        queryset = CategoryLevel4.objects.filter(created_by=self.request.user.id)
        level3_id = self.request.query_params.get('category_level3')
        if level3_id:
            queryset = queryset.filter(category_level3_id=level3_id)
        return queryset

class CategoryLevel5ViewSet(CreatedByMixin, viewsets.ModelViewSet):
    serializer_class = CategoryLevel5Serializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        queryset = CategoryLevel5.objects.filter(created_by=self.request.user.id)
        level4_id = self.request.query_params.get('category_level4')
        if level4_id:
            queryset = queryset.filter(category_level4_id=level4_id)
        return queryset

class CategoryLevel6ViewSet(CreatedByMixin, viewsets.ModelViewSet):
    serializer_class = CategoryLevel6Serializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        queryset = CategoryLevel6.objects.filter(created_by=self.request.user.id)
        level5_id = self.request.query_params.get('category_level5')
        if level5_id:
            queryset = queryset.filter(category_level5_id=level5_id)
        return queryset



# Fetch full category tree by project_id
class CategoriesByProjectView(APIView):
    def get(self, request, project_id):
        queryset = Category.objects.filter(project_id=project_id)
        serializer = CategorySerializer(queryset, many=True)
        return Response(serializer.data)
    
class BuildingToFlatsByProject(APIView):
    def get(self, request, project_id):
        buildings = Building.objects.filter(project_id=project_id)
        serializer = BuildingWithAllDetailsSerializer(buildings, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


from .serializers import LevelWithFlatsSerializer

class LevelsWithFlatsByBuilding(APIView):
    def get(self, request, building_id):
        levels = Level.objects.filter(building_id=building_id).order_by('id')
        serializer = LevelWithFlatsSerializer(levels, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class TransferRuleViewSet(viewsets.ModelViewSet):
    queryset = TransferRule.objects.all()
    serializer_class = TransferRuleSerializer

    def get_queryset(self):
        project_id = self.request.query_params.get('project_id')
        if project_id:
            return self.queryset.filter(project__id=project_id)
        return self.queryset

    def create(self, request, *args, **kwargs):
        project_id = request.data.get("project_id") or request.data.get("project")
        if not project_id:
            return Response({"message": "Project ID is required"}, status=400)
        obj, created = TransferRule.objects.update_or_create(
            project_id=project_id,
            defaults={
                "flat_level": request.data.get("flat_level", False),
                "room_level": request.data.get("room_level", False),
                "checklist_level": request.data.get("checklist_level", False),
                "question_level": request.data.get("question_level", True),
            },
        )
        serializer = self.get_serializer(obj)
        return Response({"message": "Saved!", "data": serializer.data}, status=200)
    

#class ProjectsByIdsAPIView(APIView):
#    permission_classes = [permissions.IsAuthenticated]  # or AllowAny if public
#
#    def post(self, request):
#        ids = request.data.get("ids")
#        if not ids or not isinstance(ids, list):
#            return Response({"detail": "List of ids required as 'ids'"}, status=400)
#
#        projects = Project.objects.filter(id__in=ids)
#        data = ProjectSerializer(projects, many=True).data

        # Return as dict: {id: project_obj}
#        result = {str(item['id']): item for item in data}
#        return Response(result,status=200)


class ProjectsByOrganizationView(APIView):
    def get(self, request, organization_id):
        projects = Project.objects.filter(organization_id=organization_id)
        serializer = ProjectSerializer(projects, many=True)
        return Response(serializer.data)
    

#class ProjectsByOwnershipParamView(APIView):
#    permission_classes = [IsAuthenticated]
#
#    def get(self, request):
#        entity_id = request.query_params.get('entity_id')
#        company_id = request.query_params.get('company_id')
#        organization_id = request.query_params.get('organization_id')
#
#        if entity_id:
#            projects = Project.objects.filter(entity_id=entity_id)
#        elif company_id:
#            projects = Project.objects.filter(company_id=company_id)
#        elif organization_id:
#            projects = Project.objects.filter(organization_id=organization_id)
#        else:
#            projects = Project.objects.none()
#
#        serializer = ProjectSerializer(projects, many=True)
#        print(serializer.data)
#        return Response(serializer.data)

import requests
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from .models import Project
from .serializers import ProjectSerializer


class ProjectsByOwnershipParamView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        entity_id = request.query_params.get('entity_id')
        company_id = request.query_params.get('company_id')
        organization_id = request.query_params.get('organization_id')

        if entity_id:
            projects = Project.objects.filter(entity_id=entity_id)
        elif company_id:
            projects = Project.objects.filter(company_id=company_id)
        elif organization_id:
            projects = Project.objects.filter(organization_id=organization_id)
        else:
            projects = Project.objects.none()

        serializer = ProjectSerializer(projects, many=True)
        data = serializer.data

        logo = None

        # Call organization service if organization_id exists
        if organization_id:
            try:
                url = f"https://konstruct.world/organizations/organizations/{organization_id}/"

                headers = {
                    "Authorization": request.headers.get("Authorization")
                }

                response = requests.get(url, headers=headers)

                if response.status_code == 200:
                    org_data = response.json()
                    logo = org_data.get("logo")

            except Exception as e:
                print("Organization API error:", e)

        return Response({
            "organization_logo": logo,
            "projects": data
        })

# views.py (add near other APIViews)

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status, permissions

from .models import Flat, Building, Project


class FlatsBuildingProjectByIdsAPIView(APIView):
    """
    POST /projects/flats/building-project/by-ids/

    Body:
    {
      "flat_ids": [6288, 6289, 7001]
    }

    Response:
    {
      "count": 3,
      "results": [
        {"flat_id": 6288, "project_id": 118, "building_id": 171, "project_name": "...", "building_name": "..."},
        ...
      ],
      "not_found": [7001]
    }
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        flat_ids = request.data.get("flat_ids")

        if not flat_ids or not isinstance(flat_ids, list):
            return Response(
                {"detail": "flat_ids is required and must be a list."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # clean + keep order, remove junk
        cleaned = []
        for x in flat_ids:
            try:
                if x in (None, "", "null"):
                    continue
                cleaned.append(int(x))
            except Exception:
                continue

        if not cleaned:
            return Response(
                {"detail": "flat_ids must contain valid integers."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # unique ids for query (but we will return in input order)
        unique_ids = list(dict.fromkeys(cleaned))

        flats = (
            Flat.objects
            .select_related("project", "building")
            .filter(id__in=unique_ids)
        )

        flat_map = {f.id: f for f in flats}

        results = []
        not_found = []

        for fid in cleaned:  # input order preserved (including duplicates if user sends)
            f = flat_map.get(fid)
            if not f:
                not_found.append(fid)
                continue

            results.append({
                "flat_id": f.id,
                "project_id": f.project_id,
                "building_id": f.building_id if f.building_id else None,
                "project_name": getattr(f.project, "name", None),
                "building_name": getattr(f.building, "name", None) if f.building_id else None,
            })

        return Response(
            {
                "count": len(results),
                "results": results,
                "not_found": not_found,
            },
            status=status.HTTP_200_OK,
        )
