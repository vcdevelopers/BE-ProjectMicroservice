from django.db import models
from django.core.exceptions import ValidationError


class AllPurpose(models.Model):
    name = models.CharField(max_length=100, unique=True)
    created_by = models.IntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

class ClientPurpose(models.Model):
    client_id = models.IntegerField() 
    purpose = models.ForeignKey(AllPurpose, on_delete=models.CASCADE, related_name='client_purposes')
    assigned_by = models.IntegerField()
    assigned_at = models.DateTimeField(auto_now_add=True)
    delete=models.BooleanField(default=False)

    def __str__(self):
        return f"Client {self.client_id} - {self.purpose.name}"






class Project(models.Model):
    name = models.CharField(max_length=100)
    organization_id = models.IntegerField(null=False, blank=False)
    company_id = models.IntegerField(null=True, blank=True)
    entity_id = models.IntegerField(null=True, blank=True)
    image = models.ImageField(upload_to='project_images/', default='project_images/Project.png')
    created_by = models.IntegerField()
    skip_supervisory = models.BooleanField(default=False)
    checklist_repoetory= models.BooleanField(default=False)
    maker_to_chechker=models.BooleanField(default=False)
    latitude = models.DecimalField(max_digits=22, decimal_places=16, null=True, blank=True)
    longitude = models.DecimalField(max_digits=22, decimal_places=16, null=True, blank=True)
    geofence_radius = models.IntegerField(default=100)
    geofence_enabled = models.BooleanField(default=True)
    updated_by = models.IntegerField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def is_geofence_configured(self):
        return bool(self.geofence_enabled and self.latitude is not None and self.longitude is not None)

    def clean(self):
        owners = [self.organization_id, self.company_id, self.entity_id]
        if sum(bool(owner) for owner in owners) < 1:
            raise ValidationError('At least one of organization_id, company_id, or entity_id must be set.')

    def __str__(self):
        return f"{self.name} (Org: {self.organization_id}, Co: {self.company_id}, Ent: {self.entity_id})"









from django.db.models import Q  

class Purpose(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    name = models.ForeignKey(ClientPurpose, on_delete=models.CASCADE, related_name='purposes')
    is_active = models.BooleanField(default=True)
    is_current = models.BooleanField(default=False)

    class Meta:
        unique_together = ('project', 'name')
#        constraints = [
#            models.UniqueConstraint(fields=['project'], condition=Q(is_current=True), name='unique_current_purpose_per_project')]

    def __str__(self):
        return f"{self.project.name}  {self.name}"


class Phase(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='phases')
    purpose = models.ForeignKey(Purpose, on_delete=models.CASCADE, related_name='phases')
    name = models.CharField(max_length=100)
    sequence = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.project.name} - {self.name}"

class Stage(models.Model):
    project=models.ForeignKey(Project,on_delete=models.CASCADE)
    purpose=models.ForeignKey(Purpose,on_delete=models.CASCADE)
    phase = models.ForeignKey(Phase, on_delete=models.CASCADE, related_name='stages')
    name = models.CharField(max_length=100)
    sequence = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.phase.name} - {self.name}"

class Building(models.Model):
    name = models.CharField(max_length=100)
    project = models.ForeignKey(Project, on_delete=models.CASCADE)


    def __str__(self):
        return f"{self.project.name} - {self.name}"

class Level(models.Model):
    name = models.CharField(max_length=20, null=False, blank=False)
    building = models.ForeignKey(Building, on_delete=models.CASCADE)

    class Meta:
        unique_together=('name','building')

    def __str__(self):
        return f"{self.building.name} - {self.name}"


class Zone(models.Model):
    building = models.ForeignKey(Building, on_delete=models.CASCADE)
    level = models.ForeignKey(Level, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)

    def __str__(self):
        return f"{self.building.name} - {self.name}"


class Subzone(models.Model):
    zone = models.ForeignKey('Zone', on_delete=models.CASCADE, related_name='subzones')
    name = models.CharField(max_length=100)

    def __str__(self):
        return f"{self.zone.name} - {self.name}"

    
class Rooms(models.Model):
    Project=models.ForeignKey(Project,max_length=50,null=False,on_delete=models.CASCADE,blank=False)
    rooms = models.CharField(max_length=200, null=False, blank=False)


class Flattype(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    type_name = models.CharField(max_length=10)
    rooms = models.ManyToManyField(Rooms, related_name="flattypes")

    def __str__(self):
        return f"{self.type_name} ({self.rooms})"

FLAT_STATUS_CHOICES = [
    ('PLANNED', 'Planned'),
    ('AVAILABLE', 'Available'),
    ('BOOKED', 'Booked'),
    ('OCCUPIED', 'Occupied'),
    ('UNDER_CONSTRUCTION', 'Under Construction'),
    ('INACTIVE', 'Inactive'),
]    

class Flat(models.Model):
    project=models.ForeignKey(Project,on_delete=models.CASCADE)
    building = models.ForeignKey(Building, on_delete=models.CASCADE, null=True, blank=True)
    level = models.ForeignKey(Level, on_delete=models.CASCADE)
    flattype = models.ForeignKey(Flattype, on_delete=models.SET_NULL, null=True)
    number = models.CharField(max_length=20)
    zone = models.ForeignKey('Zone', on_delete=models.SET_NULL, null=True, blank=True)
    subzone = models.ForeignKey('Subzone', on_delete=models.SET_NULL, null=True, blank=True)
    status=models.CharField(max_length=30, choices=FLAT_STATUS_CHOICES,default='PLANNED',  )
    def __str__(self):
        building_name = self.building.name if self.building else "No Building"
        zone_name = self.zone.name if self.zone else "No Zone"
        subzone_name = self.subzone.name if self.subzone else "No Subzone"
        return f"Flat {self.number} in {building_name} - {zone_name} - {subzone_name}"


class Category(models.Model):
    project = models.ForeignKey(Project, null=False, on_delete=models.CASCADE)
    name = models.CharField(max_length=40, null=False, blank=False)
    created_by = models.IntegerField(null=True, blank=True)
    

class CategoryLevel1(models.Model):
    category = models.ForeignKey(Category, null=False, on_delete=models.CASCADE, related_name='level1')
    name = models.CharField(max_length=40, null=False, blank=False)
    created_by = models.IntegerField(null=True, blank=True)

class CategoryLevel2(models.Model):
    category_level1 = models.ForeignKey(CategoryLevel1, null=False, on_delete=models.CASCADE, related_name='level2')
    name = models.CharField(max_length=40, null=False, blank=False)
    created_by = models.IntegerField(null=True, blank=True)

class CategoryLevel3(models.Model):
    category_level2 = models.ForeignKey(CategoryLevel2, null=False, on_delete=models.CASCADE, related_name='level3')
    name = models.CharField(max_length=40, null=False, blank=False)
    created_by = models.IntegerField(null=True, blank=True)

class CategoryLevel4(models.Model):
    category_level3 = models.ForeignKey(CategoryLevel3, null=False, on_delete=models.CASCADE, related_name='level4')
    name = models.CharField(max_length=40, null=False, blank=False)
    created_by = models.IntegerField(null=True, blank=True)


class CategoryLevel5(models.Model):
    category_level4 = models.ForeignKey(CategoryLevel4, null=False, on_delete=models.CASCADE, related_name='level5')
    name = models.CharField(max_length=40, null=False, blank=False)
    created_by = models.IntegerField(null=True, blank=True)

class CategoryLevel6(models.Model):
    category_level5 = models.ForeignKey(CategoryLevel5, null=False, on_delete=models.CASCADE, related_name='level6')
    name = models.CharField(max_length=40, null=False, blank=False)
    created_by = models.IntegerField(null=True, blank=True)


class TransferRule(models.Model):
    project = models.OneToOneField(Project, on_delete=models.CASCADE, related_name='transfer_rule')
    flat_level = models.BooleanField(default=True)
    room_level = models.BooleanField(default=False)
    checklist_level = models.BooleanField(default=False)
    question_level = models.BooleanField(default=False)
    Zone_level = models.BooleanField(default=False)

    def __str__(self):
        return f"TransferRule for {self.project.name}"



from django.db.models import Q, F
from django.core.validators import MinValueValidator
from datetime import timedelta
from django.utils import timezone



SCHEDULE_STATUS_CHOICES = [
    ("PENDING", "Pending"),
    ("COMPLETED", "Completed"),
    ("REJECTED", "Rejected"),
]


class Schedule(models.Model):
    """
    A scheduled window tied to a specific project/purpose/phase/stage.
    Uses DateField as requested; switch to DateTimeField if you need times.
    """
    project = models.ForeignKey('Project', on_delete=models.CASCADE, related_name='schedules')
    purpose = models.ForeignKey('Purpose', on_delete=models.CASCADE, related_name='schedules')
    phase   = models.ForeignKey('Phase',   on_delete=models.CASCADE, related_name='schedules')
    stage   = models.ForeignKey('Stage',   on_delete=models.CASCADE, related_name='schedules')

    start_date = models.DateField()
    end_date   = models.DateField()

    # “remind before in days”
    remind_before_days = models.PositiveSmallIntegerField(default=0, validators=[MinValueValidator(0)])

    status = models.CharField(max_length=10, choices=SCHEDULE_STATUS_CHOICES, default="PENDING", db_index=True)
    rejected_by_id = models.IntegerField(null=True, blank=True)

    is_active  = models.BooleanField(default=True)
    created_by = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Fast lookups and a guard that end >= start
        indexes = [
            models.Index(fields=['project', 'purpose', 'phase', 'stage']),
            models.Index(fields=['start_date', 'end_date']),
            models.Index(fields=['is_active']),
            models.Index(fields=['status']),
        ]
        constraints = [
            models.CheckConstraint(
                check=Q(end_date__gte=F('start_date')),
                name='schedule_end_on_or_after_start'
            ),
        ]

    def clean(self):
        # 1) date ordering
        if self.end_date and self.start_date and self.end_date < self.start_date:
            raise ValidationError("end_date must be the same as or after start_date.")

        # 2) cross-consistency (everything must belong to the same project/purpose/phase)
        if self.purpose.project_id != self.project_id:
            raise ValidationError("Purpose does not belong to the selected Project.")
        if self.phase.project_id != self.project_id or self.phase.purpose_id != self.purpose_id:
            raise ValidationError("Phase does not match the selected Project/Purpose.")
        if (
            self.stage.project_id != self.project_id
            or self.stage.purpose_id != self.purpose_id
            or self.stage.phase_id != self.phase_id
        ):
            raise ValidationError("Stage does not match the selected Project/Purpose/Phase.")

    @property
    def reminder_date(self):
        """
        Computed helper (not stored): the calendar date on which to send a reminder.
        Returns a date or None if start_date is missing.
        """
        if not self.start_date:
            return None
        return self.start_date - timedelta(days=self.remind_before_days)

    def __str__(self):
        return (
            f"Schedule: {self.project.name} / {self.purpose_id} / "
            f"{self.phase.name} / {self.stage.name} [{self.start_date} → {self.end_date}]"
        )




class SchedulePerson(models.Model):
    """
    Assignees for a schedule.
    Kept as an integer user_id to match your existing pattern.
    If you later want FK to a User model, replace with:
      user = models.ForeignKey('accounts.User', on_delete=models.CASCADE)
    """
    schedule  = models.ForeignKey('Schedule', on_delete=models.CASCADE, related_name='assignees')
    user_id   = models.IntegerField()
    is_active = models.BooleanField(default=True)
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('schedule', 'user_id')
        indexes = [
            models.Index(fields=['schedule']),
            models.Index(fields=['user_id']),
            models.Index(fields=['is_active']),
        ]

    def __str__(self):
        return f"SchedulePerson: schedule={self.schedule_id} user={self.user_id} active={self.is_active}"


class ScheduleMapping(models.Model):
    """
    Arbitrary mapping data for a schedule (SQLite JSONField is supported in Django 5).
    Example shape:
      {
        "scope": {"building_id": 12, "level_id": 3, "zone_id": null},
        "targets": [{"flat_id": 101}, {"flat_id": 102}],
        "meta": {"note": "pre-handover checklist"}
      }
    """
    schedule = models.ForeignKey('Schedule', on_delete=models.CASCADE, related_name='mappings')
    mapping  = models.JSONField(default=dict, blank=True)

    created_by = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=['schedule']),
        ]

    def __str__(self):
        return f"ScheduleMapping: schedule={self.schedule_id}"








